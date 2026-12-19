// Command hostcalls lists, for each package directory it is given, every use
// of a method of the console's extension.Host (and of the ExecStreamer and
// PodForwarder interfaces an extra reaches by type assertion), read with Go's
// own parser and type checker rather than by pattern.
//
//	go run ./test/hostcalls -core <kubetower checkout> <package dir>...
//	go run ./test/hostcalls -core <kubetower checkout> -methods
//
// The checkout's own packages - `extension`, and any other the extras import
// - are type-checked from its source, and the standard library from the
// toolchain's own source (cgo off), so a Host carried through a context
// value, a sync.Map, slices.Clone or an atomic.Pointer keeps its type. The
// dependencies are empty placeholders, so nothing has to be downloaded and an
// expression whose type comes from one is untyped. Type errors are therefore
// expected and ignored - except a standard-library package that cannot be
// type-checked, which fails the run (exit 2). A method is the Host's when the
// selection resolves to the very method object declared in one of those three
// interfaces: through a field, a parameter, an alias, a getter, a closure, a
// map or a slice, an embedded field, wrap(h) or a generic - whatever the type
// checker resolves.
//
// One JSON object per line:
//
//	{"dir": ..., "file": ..., "line": n, "method": "Reveal", "kind": "call"}
//
// kind is "call" for a call or a method value of the Host's (a method value
// is credited where it is taken: the request is possible from there), and
// "own" for a method named as one of the Host's on an interface the package
// declares itself, which a Host may stand behind under another type: a
// refusal, since the scan cannot tell whose call it is.
//
// Out of reach: a Host, or a struct holding one, that comes back through a
// dependency's API (a value whose type is a dependency's, whatever is asserted
// on it afterwards, is untyped), and reflection. Neither occurs in the extras
// today.
package main

import (
	"encoding/json"
	"flag"
	"fmt"
	"go/ast"
	"go/build"
	"go/importer"
	"go/parser"
	"go/token"
	"go/types"
	"os"
	"path"
	"path/filepath"
	"sort"
	"strings"
)

const extensionPath = "github.com/thonicdev/kubetower/extension"

// The interfaces whose methods are the Host's.
var hostInterfaces = []string{"Host", "ExecStreamer", "PodForwarder"}

type use struct {
	Dir    string `json:"dir"`
	File   string `json:"file"`
	Line   int    `json:"line"`
	Method string `json:"method"`
	Kind   string `json:"kind"`
}

const modulePath = "github.com/thonicdev/kubetower"

// sources answers an import of the checkout's own module with the package
// type-checked from its source, one of the standard library with the
// toolchain's, and any other with an empty placeholder.
type sources struct {
	fset *token.FileSet
	core string
	made map[string]*types.Package
	std  types.Importer
}

// standard reports whether an import path is the standard library's: its
// first element has no dot, as `go` itself tells them apart.
func standard(importPath string) bool {
	first, _, _ := strings.Cut(importPath, "/")
	return !strings.Contains(first, ".")
}

func (p *sources) Import(importPath string) (*types.Package, error) {
	if pkg, ok := p.made[importPath]; ok {
		return pkg, nil
	}
	if importPath == "unsafe" {
		return importer.Default().Import("unsafe")
	}
	var pkg *types.Package
	if standard(importPath) {
		if p.std == nil {
			// cgo off: the source importer would otherwise run cgo on net
			// and os/user, which needs a C toolchain.
			build.Default.CgoEnabled = false
			p.std = importer.ForCompiler(p.fset, "source", nil)
		}
		std, err := p.std.Import(importPath)
		if err != nil {
			// Never left to the type checker, which ignores errors: an
			// untyped standard library hides every call made through it.
			fmt.Fprintf(os.Stderr, "hostcalls: cannot type-check %s from the toolchain's source: %v\n", importPath, err)
			os.Exit(2)
		}
		p.made[importPath] = std
		return std, nil
	}
	if rest, ok := strings.CutPrefix(importPath, modulePath+"/"); ok {
		files, err := parseDir(p.fset, filepath.Join(p.core, filepath.FromSlash(rest)))
		if err != nil {
			return nil, err
		}
		pkg, _ = check(p.fset, p, importPath, files)
	} else {
		pkg = types.NewPackage(importPath, path.Base(importPath))
		pkg.MarkComplete()
	}
	p.made[importPath] = pkg
	return pkg, nil
}

func parseDir(fset *token.FileSet, dir string) ([]*ast.File, error) {
	entries, err := os.ReadDir(dir)
	if err != nil {
		return nil, err
	}
	var files []*ast.File
	for _, e := range entries {
		name := e.Name()
		if e.IsDir() || !strings.HasSuffix(name, ".go") || strings.HasSuffix(name, "_test.go") {
			continue
		}
		f, err := parser.ParseFile(fset, filepath.Join(dir, name), nil, parser.SkipObjectResolution)
		if err != nil {
			return nil, err
		}
		files = append(files, f)
	}
	return files, nil
}

func check(fset *token.FileSet, imp types.Importer, pkgPath string, files []*ast.File) (*types.Package, *types.Info) {
	info := &types.Info{
		Types:      map[ast.Expr]types.TypeAndValue{},
		Selections: map[*ast.SelectorExpr]*types.Selection{},
		Uses:       map[*ast.Ident]types.Object{},
	}
	conf := types.Config{Importer: imp, Error: func(error) {}, FakeImportC: true}
	if strings.HasPrefix(pkgPath, "extras/") {
		// An extra is checked under its own path inside the module, so its
		// imports of the module's packages resolve as the console's do.
		pkgPath = modulePath + "/" + pkgPath
	}
	pkg, _ := conf.Check(pkgPath, fset, files, info)
	return pkg, info
}

// line is where the use is credited: the line of the name the method is
// selected on (`host` in `e.host.Reveal(`), as the pattern scan did.
func line(fset *token.FileSet, sel *ast.SelectorExpr) int {
	at := sel.Sel.Pos()
	switch x := ast.Unparen(sel.X).(type) {
	case *ast.Ident:
		at = x.Pos()
	case *ast.SelectorExpr:
		at = x.Sel.Pos()
	}
	return fset.Position(at).Line
}

func main() {
	core := flag.String("core", "", "a checkout of thonicdev/kubetower")
	methods := flag.Bool("methods", false, "print the Host's method names, one per line, and nothing else")
	flag.Parse()
	if *core == "" || (flag.NArg() == 0 && !*methods) {
		fmt.Fprintln(os.Stderr, "usage: hostcalls -core <kubetower checkout> <package dir>...")
		os.Exit(2)
	}
	fset := token.NewFileSet()
	imp := &sources{fset: fset, core: *core, made: map[string]*types.Package{}}
	ext, err := imp.Import(extensionPath)
	if err != nil || len(ext.Scope().Names()) == 0 {
		fmt.Fprintf(os.Stderr, "hostcalls: cannot read %s/extension: %v\n", *core, err)
		os.Exit(2)
	}

	// The Host's methods, as objects: an embedded interface's method is the
	// same object wherever it is selected.
	hostMethods := map[types.Object]bool{}
	names := map[string]bool{}
	for _, n := range hostInterfaces {
		obj := ext.Scope().Lookup(n)
		if obj == nil {
			fmt.Fprintf(os.Stderr, "hostcalls: %s declares no %s\n", extensionPath, n)
			os.Exit(2)
		}
		iface, ok := obj.Type().Underlying().(*types.Interface)
		if !ok {
			fmt.Fprintf(os.Stderr, "hostcalls: %s.%s is not an interface\n", extensionPath, n)
			os.Exit(2)
		}
		for i := 0; i < iface.NumMethods(); i++ {
			hostMethods[iface.Method(i)] = true
			names[iface.Method(i).Name()] = true
		}
	}

	if *methods {
		var list []string
		for n := range names {
			list = append(list, n)
		}
		sort.Strings(list)
		fmt.Println(strings.Join(list, "\n"))
		return
	}

	enc := json.NewEncoder(os.Stdout)
	for _, dir := range flag.Args() {
		files, err := parseDir(fset, dir)
		if err != nil {
			fmt.Fprintf(os.Stderr, "hostcalls: %s: %v\n", dir, err)
			os.Exit(2)
		}
		pkg, info := check(fset, imp, "extras/"+filepath.Base(dir), files)
		var uses []use
		for _, f := range files {
			ast.Inspect(f, func(n ast.Node) bool {
				sel, ok := n.(*ast.SelectorExpr)
				if !ok {
					return true
				}
				u := use{Dir: dir, File: filepath.Base(fset.Position(sel.Pos()).Filename), Line: line(fset, sel), Method: sel.Sel.Name}
				if s := info.Selections[sel]; s != nil {
					obj := s.Obj()
					if fn, ok := obj.(*types.Func); ok {
						if orig := fn.Origin(); hostMethods[orig] {
							u.Kind = "call"
						} else if names[fn.Name()] && fn.Pkg() == pkg {
							if recv := fn.Signature().Recv(); recv != nil && types.IsInterface(recv.Type()) {
								u.Kind = "own"
							}
						}
					}
				}
				if u.Kind != "" {
					uses = append(uses, u)
				}
				return true
			})
		}
		sort.Slice(uses, func(i, j int) bool {
			if uses[i].File != uses[j].File {
				return uses[i].File < uses[j].File
			}
			return uses[i].Line < uses[j].Line
		})
		for _, u := range uses {
			if err := enc.Encode(u); err != nil {
				os.Exit(2)
			}
		}
	}
}
