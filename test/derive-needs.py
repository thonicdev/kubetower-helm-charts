"""Derive what the console asks the cluster for from its source, and compare it
with charts/kubetower/console-needs.yaml.

    python test/derive-needs.py --core DIR             # compare, exit 1 on a difference
    python test/derive-needs.py --core DIR --print     # also print every request found
    python test/derive-needs.py --self-test --core DIR # prove the scan and the comparison can fail, then compare

DIR is a checkout of https://github.com/thonicdev/kubetower, at the commit the
list names under `derivedFrom` - CI fetches exactly that one. The role is
rendered from the list (templates/rbac.yaml), and test/console-needs-check.py
holds the role to the list; this holds the list to the console.

**A best-effort check, not a proof.** It reads Go as text, with patterns, and
no Go toolchain - so it runs wherever Python does, and it can be fooled by a
shape of code it has no pattern for. What it does to narrow that gap is refuse
what it cannot classify rather than skip it: every typed client chain, every
raw REST request, every dynamic client call, every `.Watch(` and watch option,
every metrics.k8s.io path and every access review must be one it can read or
one named in a table below with what it expands to. A shape it has never seen
fails the run. A request hidden behind indirection it cannot follow - a client
passed through three functions, a path assembled elsewhere - can still pass.
The rendered role is held to the list exactly; the list is held to the source
only as well as this scan reads it.

**What it reads.**

- a list page's question, `InNamespace("apps", "v1", "deployments", ns)` or
  `ClusterScoped(...)`;
- an access review's question, `Attributes{Verb: "get", Resource: "pods", ...}`,
  and the `.Attributes("get", ...)` and `edit.Attributes(..., "create", "eviction")`
  helpers;
- a typed client call, `CoreV1().Pods(ns).List`, also when the namespaced
  client is held in a variable first, `...GetLogs` (pods/log), and the
  SubjectAccessReview;
- a dynamic client call on a resource spelt out in the same file or inline,
  `Resource(crdGVR).List`;
- a raw REST request, `RESTClient().Post().Resource("pods")...SubResource("exec")`;
- metrics.k8s.io paths, and Prometheus through `services/proxy`;
- the WebSocket upgrade of an exec or a port-forward, which is a GET and is
  authorised as `get` on the subresource as well as `create`;
- the verbs every write is made with, from internal/edit and internal/actions.

**The extras**, each package under `extras/` that cmd/kubetower/main.go
compiles in, are read apart from the rest and attributed to their key - the
key `extras:` in values.yaml names. An extra reaches the cluster only through
`extension.Host`, so what is read there is:

- every `extension.ListQuery{GVR: ...}`, a list of the resource its GVR names:
  a variable spelt out in the extra's package, `crd.GVR()` for the custom
  resources whose `plural.group` constants the same file names, or an
  expression placed in EXTRA_GVRS below;
- every typed client call, as for the console's own code;
- every other Host method, as HOST_METHODS says it expands.

A Host method this scan does not know, a `ListQuery` GVR it cannot place and
`crd.GVR()` in a file naming no custom resource each fail the run.

Comments, strings and runes are first blanked in one lexical pass, as Go's
scanner reads them. The Host's names are those declared of one of its types
anywhere in the extra's package, grouped names included. A call through a
field (`e.host.X(`, `(e.host).X(`, `e.host.(extension.ExecStreamer).X(`) is
the Host's in any function; a bare name is, where nothing else declares it,
and so is every name bound to it within the function: a Host field under any
path, in parentheses or through a pointer; another name already bound; a
type assertion to `ExecStreamer` or `PodForwarder`; in a short, var,
multiple or if/else if/switch/for init assignment, closures included. A use
it cannot follow fails the run instead: a method value, a type assertion or
switch to anything else, a getter returning it, a package-level alias
anywhere in a file, an embedded Host, an interface of the extra's own that
declares one of the Host's methods. Known limits, which can still pass: a
Host kept in a map, a slice or a channel; returned by a function that is not
a plain getter; bound by a statement written on one line with the function
or block that holds it, which gofmt never writes.

**What it compares.** Every request the console's own code makes must be in
the list, under a switch other than an extra's. Every line in
the list must be a request found - except writes, which are the chart's choice
of kinds: the editor and Delete reach any kind the console lists, so a write in
the list must be a kind the console lists with a verb it writes with, and that
is all; and `delete` on every kind, `*` on `*`, is a write the list may
choose when the source deletes at all, since Delete takes its kind at run
time. The SelfSubjectAccessReview needs no grant (Kubernetes' own
system:basic-user role holds it) and is not compared.

Every request an extra makes must be in the list on a line whose switch is
that extra (`extras.<key>`), or on a line that names the extra under
`extras:` - a request the console makes as well, granted by the console's own
switch. Every `extras.<key>` line, and every extra named under `extras:`, must
be a request that extra makes, and every key must be an extra the binary
compiles in. An extra that reads "any kind" (Argo CD's tab on every page) is
read as the console's own list pages, already compared, and the
custom-resource wildcard, which must name it.

Exit status: 0 the list and the source agree, 1 they differ, 2 the source could
not be read. The last is not a pass.
"""

import argparse
import os
import re
import sys
from collections import defaultdict

import yaml

NEEDS = "charts/kubetower/console-needs.yaml"

# The typed clientset's group accessors, and the API group each one reaches.
CLIENTS = {
    "CoreV1": "", "AppsV1": "apps", "BatchV1": "batch",
    "NetworkingV1": "networking.k8s.io", "DiscoveryV1": "discovery.k8s.io",
    "AutoscalingV1": "autoscaling", "AutoscalingV2": "autoscaling", "PolicyV1": "policy",
    "SchedulingV1": "scheduling.k8s.io", "NodeV1": "node.k8s.io",
    "CoordinationV1": "coordination.k8s.io",
    "AdmissionregistrationV1": "admissionregistration.k8s.io",
    "RbacV1": "rbac.authorization.k8s.io", "StorageV1": "storage.k8s.io",
    "AuthorizationV1": "authorization.k8s.io", "EventsV1": "events.k8s.io",
    "ApiextensionsV1": "apiextensions.k8s.io", "AppsV1beta1": "apps",
    "BatchV1beta1": "batch", "PolicyV1beta1": "policy", "StorageV1beta1": "storage.k8s.io",
}
METHODS = {"List": "list", "Get": "get", "Create": "create", "Patch": "patch",
           "Delete": "delete", "DeleteCollection": "deletecollection", "Update": "update",
           "UpdateStatus": "update", "Watch": "watch", "Apply": "patch"}
REST_VERBS = {"Get": "get", "Post": "create", "Put": "update", "Patch": "patch", "Delete": "delete"}
WRITE_VERBS = {"create", "patch", "delete", "update", "deletecollection"}

# An access review whose resource, or verb, is only known at run time: the
# file it is in, the verb as the source writes it (a literal, or the
# expression), and what it expands to.
#
#   listed-get       `get` on every kind with a list page: the drawer opens any
#                    of them by name
#   writes           a write on any kind the console lists: the chart chooses
#                    which kinds rbac.write grants
#   file-gvrs        the verb on every resource spelt out in the same file
#   custom-resources the verb on every custom resource: the wildcard
#   none             no request of the core's own:
#                    - the bodies of InNamespace and ClusterScoped, whose calls
#                      are read as list questions;
#                    - an audit record rebuilt from what was reviewed, which asks
#                      the cluster nothing;
#                    - the extension host, which reviews the requests the
#                      extras make; those are read from extras/ itself, and
#                      attributed to the extra that makes them.
DYNAMIC = {
    ("internal/resources/fetch.go", "list"): "none",
    ("internal/access/record.go", "r.Verb"): "none",
    ("internal/web/host.go", "list"): "none",
    # Argo CD's install prerequisite: the get, by name, of the Application an
    # install would create, in the kind found installed. Reviewed for the person.
    ("internal/web/apiprereq.go", "get"): "none",
    ("internal/web/host.go", "get"): "none",
    ("internal/detail/detail.go", "verb"): "listed-get",
    ("internal/changes/changes.go", "get"): "listed-get",
    ("internal/changes/changes.go", "list"): "file-gvrs",
    ("internal/detail/usedby.go", "list"): "file-gvrs",
    # The review of each list the drawer's owned-object events make; the
    # lists themselves are typed calls in the same file, read on their own.
    ("internal/detail/owned.go", "list"): "none",
    ("internal/edit/door.go", "verb"): "writes",
    ("internal/customresources/customresources.go", "list"): "custom-resources",
    ("internal/customresources/customresources.go", "get"): "custom-resources",
    # The `use` question about one extension, on extras.kubetower.dev: asked
    # about the person, answered by the cluster's RBAC, and granted to nobody
    # by this chart - a SubjectAccessReview needs no rule on what it names.
    ("internal/web/extras.go", "use"): "none",
    # The reviews of the namespace's quota and limit-range lists; the lists
    # themselves are typed calls in the same file, read on their own.
    ("internal/detail/namespace.go", "list"): "none",
}

# A dynamic client call whose resource is only known at run time: the file and
# the argument to Resource(), and what it requests. A string is the reason the
# request is already counted - the access review that guards it, read above. A
# list names the requests it makes.
DYNAMIC_CLIENT = {
    ("internal/actions/drain.go", "pods.Resource"): [("", "pods", "list")],
    ("internal/changes/changes.go", "mapping.Resource"): "the drawer's get, reviewed in the same file",
    ("internal/customresources/customresources.go", "gvr"): "custom resources, reviewed in the same file",
    ("internal/customresources/customresources.go", "definition.GVR()"): "custom resources, reviewed in the same file",
    ("internal/detail/detail.go", "l.Resource"): "the drawer's get, reviewed in the same file",
    ("internal/detail/usedby.go", "resource"): "the used-by lists, reviewed in the same file",
    ("internal/edit/create.go", "where.Resource"): "writes, reviewed in internal/edit/door.go",
    ("internal/edit/edit.go", "where.Resource"): "writes, reviewed in internal/edit/door.go",
    ("internal/web/host.go", "q.GVR"): "the extension host, reviewed in the same file",
    ("internal/web/hostlisteach.go", "q.GVR"): "the extension host's walk of one kind, reviewed in internal/web/host.go",
    ("internal/web/apiprereq.go", "found.resource"): "the Application get of the Argo CD prerequisite, reviewed in the same file",
}

# A typed client handed to a function instead of called where it is made: the
# file, the function it is handed to, and what that function calls on it. The
# function's parameter is an interface naming those methods alone.
HANDED_CLIENT = {
    # The tool container's wait polls the pod with Get until the container
    # runs (terminal.WaitTools, whose parameter has Get only).
    ("internal/web/hosttools.go", "terminal.WaitTools"): [("", "pods", "get")],
}

# A helper call building an access review whose verb is not written at the
# call: the file and the call's arguments.
DYNAMIC_HELPER = {
    ("internal/actions/needs.go", "where, target, verb, subresource"): "the `on` helper, whose calls are read as writes",
    # The create affordance: edit.Create's own question, asked to say whether
    # the page offers "+"; the create is internal/edit's, read as a write there.
    ("internal/web/apicreate.go", 'where, edit.Target{Namespace: namespace}, "create", ""'): "the create affordance, read as a write in internal/edit",
    # The edit affordance: the `patch` the write door reviews a manifest or
    # data save with, asked to say whether the drawer offers editing; the
    # patch is internal/edit's, read as a write there.
    ("internal/web/access.go", 'where, target, "patch", ""'): "the edit affordance, read as a write in internal/edit",
}

# The Kubernetes project's own kinds that have no list page of their own and
# are read through the custom-resource path (customresources.go's dynamic
# list and get), one descriptor each. The wildcard of rbac.customResources
# covers them; a line naming one of them grants that kind alone, without the
# wildcard - which the list may do, so `get` and `list` on each is a choice.
NATIVE_FILE = "internal/customresources/native.go"
NATIVE_KIND = re.compile(r'\bgroup:\s*"([^"]*)"\s*,\s*resource:\s*"([^"]+)"')

# Files that issue a raw GET by path (AbsPath). Each path they build is read
# by the metrics.k8s.io rule; a raw path in any other file fails the run.
ABS_PATH_FILES = {"internal/metrics/metrics.go", "internal/overview/metrics.go"}

# Files that issue a raw GET by a path built at run time from a kind the
# console already lists, and what that request is: the file and why it is
# already counted.
ABS_PATH_LISTED = {
    # The extension host's table read of one kind an extra lists: the same
    # `list` as its ListQuery, read from extras/ and attributed to the extra.
    "internal/web/hostlisttable.go": "an extra's list, as a table",
    # The kinds column's occupancy: one row, metadata only, of a kind the
    # menu shows - a `list` its list page (or the custom-resource wildcard)
    # already asks for, under the caller's read door.
    "internal/resources/anyobject.go": "the kinds column's occupancy, a list of a kind already listed",
}

# Calls named Watch that are not a Kubernetes watch: the file and the receiver.
NOT_A_WATCH = {
    # The console's own update check, re-asked on a timer; not the cluster.
    ("internal/launch/run.go", "p.updates"),
    # The kubeconfig files, read again every few seconds when they change
    # (cluster.Manager.Watch); a local file, not the cluster.
    ("internal/launch/run.go", "clusters"),
}

ARGS = r'\((?:[^()]|\((?:[^()]|\([^()]*\))*\))*\)'   # a call's arguments, two levels of nesting
CLIENT_RE = "|".join(sorted(CLIENTS, key=len, reverse=True))
METHOD_RE = "|".join(sorted(METHODS, key=len, reverse=True))

LIST_QUESTION = re.compile(r'\b(?:InNamespace|ClusterScoped)\(\s*"([^"]*)"\s*,\s*"[^"]*"\s*,\s*"([^"]+)"')
ATTRIBUTES = re.compile(r'\bAttributes\{([^{}]*)\}')
FIELD = re.compile(r'\b(Verb|Group|Resource|Subresource)\s*:\s*("([^"]*)"|[^,}\n]+)')
ATTR_CALL = re.compile(r'\.Attributes(' + ARGS + ')')
CLIENT_CALL = re.compile(r'\.(' + CLIENT_RE + r')\(\)')
TYPED = re.compile(r'\.(' + CLIENT_RE + r')\(\)\s*\.\s*(\w+)' + ARGS + r'\s*\.\s*(\w+)\b')
TYPED_HELD = re.compile(r'\b(\w+)\s*:?=\s*[\w.]*\.(' + CLIENT_RE + r')\(\)\s*\.\s*(\w+)' + ARGS + r'[ \t]*(?:;|\n|$)')
REST_CLIENT = re.compile(r'RESTClient\(\)')
# A Patch names its patch type, `Patch(types.StrategicMergePatchType)`.
REST_CHAIN = re.compile(r'RESTClient\(\)\s*\.\s*(Get|Post|Put|Patch|Delete)\((?:types\.\w+)?\)((?:\s*\.\s*\w+' + ARGS + r')*)')
REST_HELD = re.compile(r'\b(\w+)(?:\s*,\s*\w+)?\s*:?=\s*[\w.()]*RESTClient\(\)(?:\.\(\*rest\.RESTClient\))?[ \t]*(?:;|\n|$)')
ABS_PATH = re.compile(r'\bAbsPath\(')
GVR_VAR = re.compile(r'\b(\w+)\s*(?::=|=)\s*schema\.GroupVersionResource\{([^{}]*)\}')
GVR_ANY = re.compile(r'GroupVersionResource\{([^{}]*)\}')
GVR_CALL = re.compile(r'\bgvr\(\s*"([^"]*)"\s*,\s*"[^"]*"\s*,\s*("([^"]*)"|\w+)\s*\)')
CONST = re.compile(r'\b(\w+)\s*=\s*"([a-z0-9.]+)"')
DYN_RESOURCE = re.compile(r'\.Resource\(((?:[^()]|\([^()]*\))+)\)')
SERVICE_PROXY = re.compile(r'"/api/v1/namespaces/%s/services/%s:%d/proxy')
METRICS_LINE = re.compile(r'metricsAPIPath|/apis/metrics\.k8s\.io')
WS_EXEC = re.compile(r'NewWebSocketExecutor\([^()]*"GET"')
WS_FORWARD = re.compile(r'NewSPDYOverWebsocketDialer\(')
WATCH_CALL = re.compile(r'\.\s*Watch\(')
WATCH_OPTION = re.compile(r'\bWatch\s*:\s*true\b|NewSharedInformer|NewInformer\(|NewListWatch|NewFilteredListWatch|watch=true')
WRITE_CALL = re.compile(r'\b(?:perform\(ctx,\s*where,\s*target,|on\(|edit\.Attributes\(\w+,\s*edit\.Target\{[^{}]*\},)\s*"(\w+)"\s*,\s*"(\w*)"')
KIND_ROW = re.compile(r'^\s*Kind:\s*"(\w+)"', re.M)


def go_files(core, under=None):
    """Every non-test Go file of the console's own module: not another module
    nested in it, not a test helper package, not the web front end, and not
    the extras, which are read apart (scan_extras). With under, only the files
    below that directory of the module, the extras included."""
    root = os.path.abspath(core)
    nested = {os.path.abspath(dp) for dp, _, fs in os.walk(core) if "go.mod" in fs} - {root}
    for dirpath, dirnames, filenames in os.walk(os.path.join(core, under) if under else core):
        here = os.path.abspath(dirpath)
        dirnames[:] = [d for d in dirnames
                       if d not in {"testdata", "vendor", "node_modules", ".git"}
                       and not (here == root and d in {"web", "extras"} and under is None)
                       and os.path.join(here, d) not in nested
                       and not d.endswith("test")]
        for f in filenames:
            if f.endswith(".go") and not f.endswith("_test.go"):
                path = os.path.join(dirpath, f)
                yield os.path.relpath(path, core).replace(os.sep, "/"), path


def line_of(text, pos):
    return text.count("\n", 0, pos) + 1


class Scan:
    def __init__(self):
        self.found = defaultdict(set)      # (group, resource, verb) -> {file:line}
        self.dynamic = defaultdict(set)    # expansion -> {(file, verb, file:line)}
        self.unplaced = []                 # (file:line, what)
        self.listed = {}                   # (group, resource) -> file, from the list pages
        self.kinds = set()                 # the kinds table's Kind names
        self.write_verbs = set()           # (verb, subresource)
        self.file_gvrs = defaultdict(set)  # file -> {(group, resource)}
        self.native = {}                   # (group, resource) -> file:line, from NATIVE_FILE
        self.handed = set()                # HANDED_CLIENT entries met
        self.files = 0

    def add(self, group, resource, verb, where):
        self.found[(group, resource, verb)].add(where)


def gvr_fields(body, consts):
    fields = dict(re.findall(r'\b(Group|Resource)\s*:\s*("[^"]*"|\w+)', body))
    def value(v):
        if v is None:
            return ""
        if v.startswith('"'):
            return v.strip('"')
        return consts.get(v)
    group, resource = value(fields.get("Group")), value(fields.get("Resource"))
    if resource is None or group is None or not resource:
        return None
    return group, resource


def literals(args):
    return re.findall(r'"([^"]*)"', args)


def scan_file(scan, rel, text):
    # Whole-line comments are prose, not code: blanked, keeping line numbers.
    text = re.sub(r'(?m)^[ 	]*//.*$', '', text)
    consts = dict(CONST.findall(text))
    at = lambda m: f"{rel}:{line_of(text, m.start())}"
    unplaced = lambda m, what: scan.unplaced.append((at(m), " ".join(what.split())[:160]))

    # List pages.
    for m in LIST_QUESTION.finditer(text):
        scan.add(m.group(1), m.group(2), "list", at(m))
        if rel == "internal/resources/fetch.go":
            scan.listed[(m.group(1), m.group(2))] = at(m)
    if rel == NATIVE_FILE:
        for m in NATIVE_KIND.finditer(text):
            scan.native[(m.group(1), m.group(2))] = at(m)
    if rel == "internal/resources/kinds.go":
        scan.kinds |= set(KIND_ROW.findall(text))

    # Access reviews, as literals.
    for m in ATTRIBUTES.finditer(text):
        fields = {k: (lit if raw.startswith('"') else None, raw.strip())
                  for k, raw, lit in FIELD.findall(m.group(1))}
        if "Verb" not in fields:
            continue  # a zero value, compared against; not a question
        verb, verb_raw = fields["Verb"]
        resource = fields.get("Resource", (None, ""))[0]
        group = fields.get("Group", ("", ""))[0]
        sub = fields.get("Subresource", ("", ""))[0]
        if verb is not None and resource is not None and group is not None and sub is not None:
            scan.add(group, resource + (f"/{sub}" if sub else ""), verb, at(m))
            continue
        key = (rel, verb if verb is not None else verb_raw)
        if key in DYNAMIC:
            scan.dynamic[DYNAMIC[key]].add((rel, key[1], at(m)))
        else:
            unplaced(m, "Attributes{" + m.group(1) + "}")

    # Access reviews, through a helper: where.Attributes("get", ...),
    # edit.Attributes(where, target, "create", "eviction").
    for m in ATTR_CALL.finditer(text):
        args = m.group(1)[1:-1]
        if re.match(r'\s*\w+\s+\w+', args) or "string" in args:
            continue  # the helper's own declaration
        lits = literals(args)
        verbs = [v for v in lits if v in WRITE_VERBS | {"get", "list"}]
        if not verbs:
            if (rel, " ".join(args.split())) in DYNAMIC_HELPER:
                continue
            unplaced(m, ".Attributes(" + args + ")")
        elif verbs[0] == "get":
            scan.dynamic["listed-get"].add((rel, "get", at(m)))
        elif verbs[0] in WRITE_VERBS:
            pass  # read by WRITE_CALL below, in internal/edit and internal/actions
            if not rel.startswith(("internal/edit/", "internal/actions/")) \
                    and (rel, " ".join(args.split())) not in DYNAMIC_HELPER:
                unplaced(m, ".Attributes(" + args + ")")
        else:
            unplaced(m, ".Attributes(" + args + ")")

    # Typed clients: chained, or held in a variable and called later.
    consumed = set()
    for m in TYPED.finditer(text):
        client, method, call = m.groups()
        consumed.add(m.start())
        if method == "RESTClient":
            continue  # read by the REST rules below
        resource = method.lower()
        if call == "GetLogs" and resource == "pods":
            scan.add("", "pods/log", "get", at(m))
        elif resource == "selfsubjectaccessreviews":
            continue  # granted to everybody by system:basic-user
        elif call in METHODS:
            scan.add(CLIENTS[client], resource, METHODS[call], at(m))
        else:
            unplaced(m, m.group(0))
    held = {}
    for m in TYPED_HELD.finditer(text):
        client, method = m.group(2), m.group(3)
        consumed.add(m.start(2) - 1)
        held[m.group(1)] = (CLIENTS[client], method.lower(), at(m))
    for name, (group, resource, where) in held.items():
        uses = list(re.finditer(r'\b' + name + r'\s*\.\s*(\w+)\(', text))
        for u in uses:
            call = u.group(1)
            if call == "GetLogs" and resource == "pods":
                scan.add("", "pods/log", "get", at(u))
            elif call in METHODS:
                scan.add(group, resource, METHODS[call], at(u))
            else:
                unplaced(u, u.group(0))
    for m in CLIENT_CALL.finditer(text):
        if m.start() in consumed:
            continue
        line_start = text.rfind("\n", 0, m.start()) + 1
        callee = re.search(r'([\w.]+)\((?:[^()]|\([^()]*\))*$', text[line_start:m.start()])
        key = (rel, callee.group(1)) if callee else None
        if key in HANDED_CLIENT:
            scan.handed.add(key)
            for group, resource, verb in HANDED_CLIENT[key]:
                scan.add(group, resource, verb, at(m))
        else:
            unplaced(m, text[m.start():m.start() + 120])

    # Raw REST requests.
    chained = {m.start() for m in REST_CHAIN.finditer(text)}
    for m in REST_CHAIN.finditer(text):
        chain = m.group(2)
        res = re.search(r'\.\s*Resource\("(\w+)"\)', chain)
        sub = re.search(r'\.\s*SubResource\("(\w+)"', chain)
        if res:
            resource = res.group(1) + (f"/{sub.group(1)}" if sub else "")
            scan.add("", resource, REST_VERBS[m.group(1)], at(m))
        elif "AbsPath(" not in chain:
            unplaced(m, m.group(0))
    rest_held = {m.start() for m in REST_HELD.finditer(text)}
    for m in REST_CLIENT.finditer(text):
        if m.start() in chained:
            continue
        line_start = text.rfind("\n", 0, m.start()) + 1
        if not any(line_start <= h <= m.start() for h in rest_held):
            unplaced(m, text[line_start:m.end() + 60])
    for m in ABS_PATH.finditer(text):
        if rel not in ABS_PATH_FILES and rel not in ABS_PATH_LISTED:
            unplaced(m, text[m.start():m.start() + 120])

    # metrics.k8s.io, by path: every line that names it is read. A path ending
    # in /pods or /nodes is a list, one continuing past it names an object.
    for m in re.finditer(r'^.*$', text, re.M):
        line = m.group(0)
        if not METRICS_LINE.search(line):
            continue
        named = re.search(r'/(pods|nodes)(/?)"', line)
        if named:
            scan.add("metrics.k8s.io", named.group(1), "get" if named.group(2) else "list", at(m))
        elif re.search(r'const\s+metricsAPIPath\s*=|metricsAPIPath\s*[,)]|/v1beta1"', line):
            continue  # the API's own discovery document
        else:
            unplaced(m, line)

    # Dynamic clients.
    gvr_vars = {}
    for m in GVR_VAR.finditer(text):
        fields = gvr_fields(m.group(2), consts)
        if fields:
            gvr_vars[m.group(1)] = fields
    for m in GVR_ANY.finditer(text):
        fields = gvr_fields(m.group(1), consts)
        if fields:
            scan.file_gvrs[rel].add(fields)
    for m in GVR_CALL.finditer(text):
        resource = m.group(3) if m.group(3) is not None else consts.get(m.group(2))
        if resource:
            scan.file_gvrs[rel].add((m.group(1), resource))
    for m in DYN_RESOURCE.finditer(text):
        arg = " ".join(m.group(1).split())
        if arg.startswith('"'):
            continue  # a REST builder's Resource("pods"), read above
        after = re.match(r'(?:\s*\.\s*Namespace' + ARGS + r')?\s*\.\s*(' + METHOD_RE + r')\b', text[m.end():])
        fields = gvr_vars.get(arg)
        if fields is None and arg.startswith("schema.GroupVersionResource{"):
            fields = gvr_fields(arg, consts)
        if fields is not None:
            if after:
                scan.add(fields[0], fields[1], METHODS[after.group(1)], at(m))
            else:
                unplaced(m, m.group(0))
            continue
        reason = DYNAMIC_CLIENT.get((rel, arg))
        if reason is None:
            unplaced(m, m.group(0))
        elif isinstance(reason, list):
            for group, resource, verb in reason:
                scan.add(group, resource, verb, at(m))

    # Proxies, streams, watches.
    for m in SERVICE_PROXY.finditer(text):
        scan.add("", "services/proxy", "get", at(m))
    for m in WS_EXEC.finditer(text):
        scan.add("", "pods/exec", "get", at(m))
    for m in WS_FORWARD.finditer(text):
        scan.add("", "pods/portforward", "get", at(m))
    typed_watch = {m.start(3) for m in TYPED.finditer(text) if m.group(3) == "Watch"}
    for m in WATCH_CALL.finditer(text):
        receiver = re.search(r'([\w.]+)\s*$', text[max(0, m.start() - 80):m.start()])
        if receiver and (rel, receiver.group(1)) in NOT_A_WATCH:
            continue
        if not any(abs(m.start() - t) <= 2 for t in typed_watch):
            unplaced(m, "a watch: " + text[max(0, m.start() - 60):m.end() + 20])
    for m in WATCH_OPTION.finditer(text):
        unplaced(m, "a watch: " + m.group(0))

    if rel.startswith(("internal/edit/", "internal/actions/")):
        for m in WRITE_CALL.finditer(text):
            scan.write_verbs.add((m.group(1), m.group(2)))


# An action of internal/actions that writes one fixed kind of custom resource,
# named by a constant `<Name>Kind = "<plural>.<group>"` (Argo CD's Refresh): it
# reads the object (edit.Live, a get) and patches it (edit.Send, a dry run then
# the change). Not a kind the console lists, so not among the writes on listed
# kinds below.
ACTION_KIND = re.compile(r'^\s*\w+Kind\s*=\s*"([a-z0-9-]+)\.([a-z0-9.-]+)"', re.M)


def scan_core(core):
    scan = Scan()
    for rel, path in go_files(core):
        with open(path, encoding="utf-8") as f:
            text = f.read()
        scan_file(scan, rel, text)
        if rel.startswith("internal/actions/") and not rel.endswith("_test.go"):
            for m in ACTION_KIND.finditer(text):
                where = f"{rel}:{text.count(chr(10), 0, m.start()) + 1}"
                for verb in ("get", "patch"):
                    scan.add(m.group(2), m.group(1), verb, where)
        scan.files += 1
    if scan.files == 0 or not scan.listed or not scan.native:
        print(f"read {scan.files} Go files under {core} and found no list page or no kind in {NATIVE_FILE} - "
              "this is not a checkout of the console", file=sys.stderr)
        sys.exit(2)
    return scan


# What each extension.Host method asks the cluster for, when an extra calls it.
# The Host is the console's own code (internal/web/host*.go), so every request
# here is also one the console's scan must find - checked, so that this table
# cannot drift from the source it summarises.
FORWARD = [("", "services", "get"), ("", "pods", "list"),
           ("", "pods/portforward", "create"), ("", "pods/portforward", "get")]
HOST_METHODS = {
    # Nothing by themselves: List is read from its ListQuery, Client from the
    # typed calls made on what it returns.
    "Client": [], "List": [], "ConfirmToken": [],
    # A `get pods/log` review about the person, through the console's gate:
    # nothing is read from the cluster.
    "MayReadLogs": [],
    # The custom-resource catalogue.
    "Definitions": [("apiextensions.k8s.io", "customresourcedefinitions", "list")],
    # One key of one named Secret, reviewed for the person first.
    "Reveal": [("", "secrets", "get")],
    # The Service, its pods, and the tunnel to one of them.
    "Forward": FORWARD,
    # The tunnel to one port of one pod (extension.PodForwarder, reached by a
    # type assertion): `create pods/portforward` on the pod, and the `get` of
    # its upgrade (console-needs.yaml's header).
    "ForwardPod": [("", "pods/portforward", "create"), ("", "pods/portforward", "get")],
    # metrics-server's figures.
    "ContainerUsage": [("metrics.k8s.io", "pods", "list")],
    # Prometheus: found among the Services, asked through the service proxy,
    # or through a port-forward when the proxy is refused.
    "UsageWindow": [("", "services", "list"), ("", "services/proxy", "get")] + FORWARD,
    # Each claim's fill, out of Prometheus the same way as UsageWindow. The
    # review of `list persistentvolumeclaims` before it is about the person,
    # through the console's gate.
    "VolumeFill": [("", "services", "list"), ("", "services/proxy", "get")] + FORWARD,
    # CoreDNS: its pods, found across the namespaces, then its metrics from
    # Prometheus the same way as UsageWindow.
    "DNSWindow": [("", "pods", "list"), ("", "services", "list"), ("", "services/proxy", "get")] + FORWARD,
    # Argo CD's refresh: the Application read, then the one annotation patched
    # (a dry run first, then the change).
    "RefreshApplication": [("argoproj.io", "applications", "get"), ("argoproj.io", "applications", "patch")],
    # The kubelets' stats, through the node proxy.
    "Usage": [("", "nodes/proxy", "get")],
    # One key of one Secret, or one Service, that the console's own
    # configuration names for the extension: read as the console, through the
    # gate's read door.
    "ConfiguredSecret": [("", "secrets", "get")],
    "ConfiguredService": [("", "services", "get")],
    # The same tunnel as Forward, dug with the console's own credentials.
    "ForwardAsConsole": FORWARD,
    # A command run in a container: the WebSocket upgrade is a GET, authorised
    # as `get` on the subresource as well as `create`.
    "Exec": [("", "pods/exec", "create"), ("", "pods/exec", "get")],
    "ExecStream": [("", "pods/exec", "create"), ("", "pods/exec", "get")],
    # A tool container beside one container of a pod (console 0.6.0): the
    # patch that adds it and the exec every use of it is, both reviewed for the
    # person first; the pod read; the user its target runs as, asked by an
    # exec; the pod's memory headroom from metrics-server; then the pod read
    # until the container runs.
    "Tools": [("", "pods/ephemeralcontainers", "patch"), ("", "pods", "get"),
              ("", "pods/exec", "create"), ("", "pods/exec", "get"),
              ("metrics.k8s.io", "pods", "list")],
    # The extension's own saved setting: the console's state, not the cluster.
    "Setting": [],
}

# A ListQuery whose GVR is an expression this scan cannot resolve from the
# extra's own variables: the file and the expression, and what it reads. An
# entry is read before anything else, so it also takes a site the scan could
# have guessed at.
#
#   any-kind   every kind the console shows: its own list pages, already
#              compared, and every custom resource - the wildcard
#   a list     what the expression can be, each item one of
#                "<name>GVR"   the extra's own GVR variable of that name
#                "group/res"   a resource the extra resolves at run time
#                              (registry.Lookup of a kind it names, or a table
#                              of kinds); "res" alone is the core group. The
#                              extra's source must spell both the group and
#                              the resource, so an entry cannot outlive the
#                              code that reads it
#                "any-kind"    as above, among others
CERT = ["cert-manager.io/certificates", "cert-manager.io/certificaterequests",
        "cert-manager.io/issuers", "cert-manager.io/clusterissuers",
        "acme.cert-manager.io/orders", "acme.cert-manager.io/challenges"]
TRIVY = "aquasecurity.github.io/"
EXTRA_GVRS = {
    ("extras/argocd/owner.go", "t.gvr"): "any-kind",
    ("extras/argocd/tracked.go", "target.gvr"): "any-kind",
    # The Argo CD column answers a Pod, a ReplicaSet or a Job by the head of
    # its controller chain: the kind's own list, then its owners' lists.
    ("extras/argocd/column.go", "t.gvr"): ["podsGVR", "replicaSetsGVR", "jobsGVR"],
    ("extras/argocd/column.go", "gvr"): ["replicaSetsGVR", "jobsGVR"],
    ("extras/kubeadjust/kubeadjust.go", "kind.gvr"): ["replicaSetsGVR", "jobsGVR"],
    ("extras/kubeadjust/workload.go", "target.gvr"):
        ["apps/deployments", "apps/statefulsets", "apps/daemonsets", "batch/cronjobs"],
    ("extras/kubecron/owner.go", "gvr"): ["jobsGVR", "podsGVR"],
    # Event Intelligence's five reads of edits, one loop over a table, and the
    # namespaces it asks again, for one object, when a read was narrowed.
    ("extras/events/objects.go", "k.gvr"): ["hpaGVR", "pdbGVR", "netpolGVR", "ingressGVR", "servicesGVR"],
    ("extras/events/column.go", "j.gvr"): [
        "eventsGVR", "replicaSets", "podsGVR", "configMapsGVR",
        "hpaGVR", "pdbGVR", "netpolGVR", "ingressGVR", "servicesGVR"],
    ("extras/certmanager/certmanager.go", "crd.GVR()"): ["cert-manager.io/certificates"],
    ("extras/certmanager/overview.go", "crd.GVR()"): CERT,
    ("extras/certmanager/chain.go", "crd.GVR()"): CERT,
    ("extras/cnpg/suggest.go", "crd.GVR()"): ["postgresql.cnpg.io/clusters"],
    ("extras/cnpg/cluster.go", "crd.GVR()"): ["postgresql.cnpg.io/clusters"],
    ("extras/cnpg/overview.go", "crd.GVR()"): [
        "postgresql.cnpg.io/" + k for k in
        ("clusters", "backups", "scheduledbackups", "poolers", "databases", "databaseroles", "publications",
         "subscriptions")],
    ("extras/netinspect/read.go", "crd.GVR()"): [
        "crd.projectcalico.org/networkpolicies", "crd.projectcalico.org/globalnetworkpolicies",
        "policy.networking.k8s.io/adminnetworkpolicies", "policy.networking.k8s.io/baselineadminnetworkpolicies"],
    ("extras/netinspect/read.go", "g.GVR()"): ["cilium.io/ciliumcidrgroups"],
    ("extras/netinspect/read.go", "t.GVR()"): ["crd.projectcalico.org/tiers"],
    ("extras/netinspect/read.go", "k.crd.GVR()"): [
        "cilium.io/ciliumnetworkpolicies", "cilium.io/ciliumclusterwidenetworkpolicies"],
    # Gatekeeper's constraint kinds are made by its templates, so there is no
    # list of them: that is the custom-resource wildcard, which must name
    # `security`.
    ("extras/security/policyread.go", "crd.GVR()"): [
        "wgpolicyk8s.io/policyreports", "wgpolicyk8s.io/clusterpolicyreports",
        "openreports.io/reports", "openreports.io/clusterreports",
        "kyverno.io/clusterpolicies", "kyverno.io/policies",
        "policies.kyverno.io/validatingpolicies", "policies.kyverno.io/imagevalidatingpolicies",
        "policies.kyverno.io/namespacedvalidatingpolicies", "policies.kyverno.io/namespacedimagevalidatingpolicies",
        "any-kind"],
    ("extras/security/suggest.go", "crd.GVR()"): [
        TRIVY + "vulnerabilityreports", "wgpolicyk8s.io/policyreports", "openreports.io/reports"],
    ("extras/security/signature.go", "crd.GVR()"): [
        "wgpolicyk8s.io/policyreports", "wgpolicyk8s.io/clusterpolicyreports",
        "openreports.io/reports", "openreports.io/clusterreports"],
    ("extras/security/read.go", "crd.GVR()"): [
        TRIVY + "vulnerabilityreports", TRIVY + "configauditreports", TRIVY + "exposedsecretreports",
        "gateway.networking.k8s.io/httproutes", "gateway.networking.k8s.io/grpcroutes"],
    ("extras/security/detail.go", "crd.GVR()"): [
        TRIVY + "vulnerabilityreports", TRIVY + "configauditreports", TRIVY + "exposedsecretreports"],
    ("extras/security/sbom.go", "crd.GVR()"): [TRIVY + "sbomreports"],
    ("extras/security/compliance.go", "crd.GVR()"): [
        TRIVY + "rbacassessmentreports", TRIVY + "clusterrbacassessmentreports", TRIVY + "clustercompliancereports"],
    ("extras/security/findings.go", "crd.GVR()"): [
        TRIVY + "clustervulnerabilityreports", TRIVY + "clusterconfigauditreports",
        TRIVY + "infraassessmentreports", TRIVY + "clusterinfraassessmentreports"],
}

EXTRA_IMPORT = re.compile(r'"github\.com/thonicdev/kubetower/extras/([\w-]+)"')
EXTRA_KEY = re.compile(r'\bconst\s+Key\s*=\s*"([a-z0-9-]+)"')
LIST_QUERY = re.compile(r'\bListQuery\{')
QUERY_GVR = re.compile(r'\bGVR\s*:\s*([^,}\n]+)')
CRD_CONST = re.compile(r'\b(\w+Kind)\s*=\s*"([a-z0-9-]+)\.([a-z0-9-]+(?:\.[a-z0-9-]+)+)"')
# The Host's types: Host itself, and the interfaces an extra reaches it through
# by a type assertion (extension/execstream.go, the pod forwarder).
HOST_TYPE = re.compile(r'\*?extension\.(?:Host|ExecStreamer|PodForwarder)\b')
# A declaration of names of one of the Host's types: a struct field, a
# parameter, a package or local var, grouped names included (`a, b
# extension.Host`). It starts a line or follows ( , { ;, so a type before the
# names (`x int, h extension.Host`) is not read as one of them.
HOST_PARAM = re.compile(r'(?:^|(?<=[(,{;]))\s*(?:var\s+)?((?:\w+\s*,\s*)*\w+)\s+' + HOST_TYPE.pattern, re.M)


def host_names(code):
    """Every name declared of one of the Host's types in code."""
    return {n.strip() for m in HOST_PARAM.finditer(code) for n in m.group(1).split(",")} - {"extension"}


def blank_go(text):
    """text with every comment, string and rune literal replaced by spaces,
    its line ends kept, so every position stays the source's: one pass, as Go's
    own scanner reads it, so a quote inside a comment or a comment marker inside
    a string or a rune cannot start what it does not."""
    out, i, n = list(text), 0, len(text)
    def wipe(a, b):
        for k in range(a, b):
            if out[k] != "\n":
                out[k] = " "
    while i < n:
        c = text[i]
        if text.startswith("//", i):
            j = text.find("\n", i)
            j = n if j < 0 else j
        elif text.startswith("/*", i):
            j = text.find("*/", i + 2)
            j = n if j < 0 else j + 2
        elif c == "`":
            j = text.find("`", i + 1)
            j = n if j < 0 else j + 1
        elif c in "\"'":
            j = i + 1
            while j < n and text[j] != c and text[j] != "\n":
                j += 2 if text[j] == "\\" else 1
            j = min(j + 1, n)
        else:
            i += 1
            continue
        wipe(i, j)
        i = j
    return "".join(out)
HOST_ASSERT = re.compile(r'([\w.]+)\.\(extension\.(?:Host|ExecStreamer|PodForwarder)\)')


def braced(text, start):
    """The text from the brace at start to its match."""
    depth = 0
    for i in range(start, len(text)):
        if text[i] == "{":
            depth += 1
        elif text[i] == "}":
            depth -= 1
            if depth == 0:
                return text[start:i + 1]
    return text[start:]


class Extra:
    def __init__(self, key, directory):
        self.key, self.directory = key, directory
        self.scan = Scan()                 # the typed calls, as for the console
        self.found = defaultdict(set)      # (group, resource, verb) -> {file:line}
        self.unplaced = []


def shadowed(n, body, hosts=()):
    """Whether, in one function's body, the name n is not the Host: it is
    not declared one of the Host's types there, nor bound to the Host
    (`aliases`), and is declared as something else - a receiver, a
    parameter, a loop variable, a short or var declaration."""
    if re.search(r'\b' + n + r'\s+' + HOST_TYPE.pattern, body):
        return False
    if hosts and n in aliases(body, hosts):
        return False
    return bool(re.search(
        r'\bfor\s+(?:\w+\s*,\s*)?' + n + r'\s*:=\s*range\b'
        r'|\b' + n + r'\s*(?:,\s*\w+\s*)*:='
        r'|,\s*' + n + r'\s*:='
        r'|\bvar\s+' + n + r'\b'
        r'|[(,]\s*' + n + r'\s+[*\[\]\w.]+\s*[,)]', body))


def split_top(text):
    """text split on its commas outside brackets."""
    parts, depth, cur = [], 0, ""
    for ch in text:
        depth += ch in "([{"
        depth -= ch in ")]}"
        if ch == "," and depth == 0:
            parts.append(cur.strip())
            cur = ""
        else:
            cur += ch
    return parts + [cur.strip()]


# One statement's assignment, the statement cut at ; { } and line ends, so an
# if's or a switch's init and a closure's first line are statements of their own.
STATEMENT = re.compile(r'^\s*(?:(?:else\s+)?if\s+|switch\s+|for\s+)?(?:var\s+)?'
                       r'(\w+(?:\s*,\s*\w+)*)(?:\s+[*\[\]\w.]+)?\s*:?=\s*(.+?)\s*$')


def statements(body, braces=True):
    """body cut into statements at ; and line ends, and at { } too unless
    braces is false: the cut at braces makes an if's init and a closure's first
    line statements of their own, the line without it keeps a composite literal
    (`keys, host := []string{"a"}, e.host`) whole."""
    return re.split(r'[;{}\n]' if braces else r'[;\n]', body)


def aliases(body, hosts):
    """The names a function's body binds to the Host, followed to a fixed
    point. What is followed: a Host field under any path, in parentheses or
    through a pointer (`c := e.host`, `(e.host)`, `(*e).host`,
    `e.deps.host`); another name already bound (`c := host`, `d := c`); a
    type assertion to one of the Host's interfaces (`s, ok :=
    h.(extension.ExecStreamer)`); in a short, var, multiple or if/switch
    init assignment. What is not is refused by `unfollowed`."""
    field = re.compile(r'[\w.]*\.(?:' + "|".join(sorted(hosts)) + r')')
    found = set()
    while True:
        names_now = set(hosts) | found
        new = set()
        for st in statements(body) + statements(body, braces=False):
            m = STATEMENT.match(st)
            if not m:
                continue
            names = [x.strip() for x in m.group(1).split(",")]
            values = [re.sub(r'\s', '', v) for v in split_top(m.group(2))]
            if len(values) == 1 and len(names) == 2:          # x, ok := h.(extension.ExecStreamer)
                values.append("")
            if len(names) != len(values):
                continue
            for n, v in zip(names, values):
                if n == "_" or n in found:
                    continue
                a = HOST_ASSERT.fullmatch(v)
                base = re.sub(r'[()*]', '', a.group(1) if a else v)
                if field.fullmatch(base) or base in names_now:
                    new.add(n)
        if not new:
            return found
        found |= new


def unfollowed(body, names, hosts):
    """The uses of the Host this scan cannot follow, each a line to refuse:
    a method value, a type assertion or switch to anything but the Host's
    interfaces, a getter that returns it, a package-level alias, an embedded
    Host. Passing it as an argument or a field value is not one: the
    receiving side declares a Host type and is read there. The package level
    and the extra's own interfaces are `package_level` and `own_interfaces`."""
    out = []
    pos = 0
    for st in statements(body):
        if re.fullmatch(r'\s*' + HOST_TYPE.pattern + r'\s*', st):
            out.append((body.find(st, pos), "an embedded Host, not followed: " + st.strip()))
        pos += len(st) + 1
    if not hosts:
        return out
    alt = "|".join(sorted(names)) or "(?!)"
    fields = "|".join(sorted(hosts))
    for m in re.finditer(r'\b(' + alt + r')\.([A-Z]\w*)\b(?!\s*\()', body):
        out.append((m.start(), "a method value of the Host, not followed: " + m.group(0)))
    for m in re.finditer(r'\b(' + alt + r')\.\(\s*([\w.]+)\s*\)', body):
        if not HOST_ASSERT.fullmatch(m.group(0).replace(" ", "")):
            out.append((m.start(), "a type assertion or switch on the Host, not followed: " + m.group(0)))
    # A getter: `return e.host`, `return (e.host)`, or a name bound to the Host here.
    for m in re.finditer(r'(?m)\breturn\s+([^\n;}]+?)\s*(?=$|[;}])', body):
        for v in split_top(m.group(1)):
            v = re.sub(r'[\s()*]', '', v)
            if re.fullmatch(r'[\w.]*\.(?:' + fields + r')', v) or v in names:
                out.append((m.start(), "a getter that returns the Host, not followed: " + m.group(0).strip()))
    return out


def depth_zero_lines(code):
    """(position, line) of each line of code that starts outside every
    brace: the package level, a grouped `var (` block's lines included."""
    out, depth, pos = [], 0, 0
    for line in code.split("\n"):
        if depth == 0:
            out.append((pos, line))
        depth += line.count("{") - line.count("}")
        pos += len(line) + 1
    return out


def package_level(code, hosts):
    """The package-level aliases of the Host in one file, anywhere in it:
    `var c = reg.host`, `var c, d = x, reg.host`, in a `var (` group too."""
    out = []
    if not hosts:
        return out
    field = re.compile(r'[\w.]*\.(?:' + "|".join(sorted(hosts)) + r')|(?:' + "|".join(sorted(hosts)) + r')')
    for pos, line in depth_zero_lines(code):
        m = re.match(r'\s*(?:var\s+)?(\w+(?:\s*,\s*\w+)*)(?:\s+[*\[\]\w.]+)?\s*=\s*(.+?)\s*$', line)
        if not m or line.lstrip().startswith(("func", "type", "import", "package", "const")):
            continue
        for v in split_top(m.group(2)):
            v = re.sub(r'[\s()*]', '', v)
            a = HOST_ASSERT.fullmatch(v)
            if field.fullmatch(a.group(1) if a else v):
                out.append((pos, "a package-level alias of the Host, not followed: " + line.strip()))
                break
    return out


def own_interfaces(code):
    """An interface the extra declares with a method of the Host's: a value
    of it may be the Host under another type, which this scan does not
    follow."""
    out = []
    for m in re.finditer(r'\binterface\s*\{', code):
        body = braced(code, m.end() - 1)
        for name in re.findall(r'(?m)^\s*([A-Z]\w*)\s*\(', body) + re.findall(r'[{;]\s*([A-Z]\w*)\s*\(', body):
            if name in HOST_METHODS:
                out.append((m.start(), f"an interface of the extra's own with the Host's {name}, not followed"))
                break
    return out


def scan_extra_files(extra, files):
    """files: (rel, text). Reads every Host call and every ListQuery."""
    gvr_vars, crds = {}, {}
    for rel, text in files:
        consts = dict(CONST.findall(text))
        for m in GVR_VAR.finditer(text):
            fields = gvr_fields(m.group(2), consts)
            if fields:
                gvr_vars[m.group(1)] = fields
        for m in CRD_CONST.finditer(text):
            crds[m.group(1)] = (m.group(3), m.group(2))
    # The Host's names across the package: a field declared in one file is
    # called in another.
    package_hosts = set()
    for rel, text in files:
        package_hosts |= host_names(blank_go(text))
    for rel, text in files:
        text = re.sub(r'(?m)^[ \t]*//.*$', '', text)
        scan_file(extra.scan, rel, text)
        at = lambda pos: f"{rel}:{line_of(text, pos)}"

        # Read with strings blanked, so a call spelt inside a string (a
        # script the extra sends) is not one; and a call is not the Host's in
        # a function where its name is something else (a loop variable, a
        # receiver, a parameter of another type).
        # Comments, strings and runes are blanked in one lexical pass, every
        # position kept the source's.
        code = blank_go(text)
        funcs = [f.start() for f in re.finditer(r'(?m)^func\b', code)] + [len(code)]
        hosts = package_hosts
        for pos, why in package_level(code, hosts) + own_interfaces(code):
            extra.unplaced.append((at(pos), why))
        # A call through a field (`e.host.X(`, `(e.host).X(`, `e.host.(extension.ExecStreamer).X(`)
        # is the Host's whatever a local of the same name is; a bare name is
        # the Host's where it is not shadowed.
        tail = r'\)?(?:\.\(\s*' + HOST_TYPE.pattern + r'\s*\))?\.(\w+)\('
        for start, end in zip([0] + funcs[:-1], funcs):
            body = code[start:end]
            names = {n for n in hosts | aliases(body, hosts) if not shadowed(n, body, hosts)} if hosts else set()
            for pos, why in unfollowed(body, names, hosts):
                extra.unplaced.append((at(start + pos), why))
            calls = []
            if hosts:
                calls.append(re.compile(r'\.(' + "|".join(sorted(hosts)) + r')' + tail))
            if names:
                calls.append(re.compile(r'(?<![.\w])(' + "|".join(sorted(names)) + r')' + tail))
            seen = set()
            for call in calls:
                for m in call.finditer(code, start, end):
                    if m.end() in seen:
                        continue
                    seen.add(m.end())
                    if m.group(2) not in HOST_METHODS:
                        extra.unplaced.append((at(m.start()), "a Host method this scan does not know: " + m.group(0)))
                        continue
                    for t in HOST_METHODS[m.group(2)]:
                        extra.found[t].add(at(m.start()))

        # The kinds crd.GVR() can be: those named in code - not in a string -
        # in the function the ListQuery is in. A file names kinds in messages
        # and in other handlers, and those are not this list.
        def named_in(pos):
            start = max([f for f in funcs if f <= pos], default=0)
            end = min(f for f in funcs if f > pos)
            return {n for n in re.findall(r'\b(\w+Kind)\b', code[start:end]) if n in crds}
        for m in LIST_QUERY.finditer(text):
            body = braced(text, m.end() - 1)
            g = QUERY_GVR.search(body)
            if not g:
                extra.unplaced.append((at(m.start()), "a ListQuery naming no GVR: " + " ".join(body.split())[:120]))
                continue
            expr = g.group(1).strip()
            if (rel, expr) in EXTRA_GVRS:
                place = EXTRA_GVRS[(rel, expr)]
                if place == "any-kind":
                    place = ["any-kind"]
                everything = " ".join(t for _, t in files)
                for name in place:
                    if name == "any-kind":
                        extra.found[("*", "*", "list")].add(at(m.start()))
                    elif "/" in name:
                        group, resource = name.split("/")
                        if resource not in everything or group not in everything:
                            extra.unplaced.append((at(m.start()), f"EXTRA_GVRS names {name}, which the extra's source does not spell out"))
                            continue
                        extra.found[(group, resource, "list")].add(at(m.start()))
                    elif name not in gvr_vars:
                        extra.unplaced.append((at(m.start()), f"EXTRA_GVRS names {name}, which the extra does not spell out"))
                    else:
                        group, resource = gvr_vars[name]
                        extra.found[(group, resource, "list")].add(at(m.start()))
            elif expr in gvr_vars:
                group, resource = gvr_vars[expr]
                extra.found[(group, resource, "list")].add(at(m.start()))
            elif expr == "crd.GVR()" and named_in(m.start()):
                for name in named_in(m.start()):
                    group, resource = crds[name]
                    extra.found[(group, resource, "list")].add(at(m.start()))
            else:
                extra.unplaced.append((at(m.start()), "a ListQuery GVR this scan cannot place: " + expr))

    for t, where in extra.scan.found.items():
        extra.found[t] |= where
    extra.unplaced += extra.scan.unplaced


def scan_extras(core):
    """{key: Extra} for every extra cmd/kubetower/main.go compiles in, and the
    directories under extras/ it does not."""
    main = os.path.join(core, "cmd", "kubetower", "main.go")
    imported = []
    if os.path.exists(main):
        with open(main, encoding="utf-8") as f:
            imported = EXTRA_IMPORT.findall(f.read())
    extras, left = {}, []
    root = os.path.join(core, "extras")
    present = sorted(d for d in os.listdir(root) if os.path.isdir(os.path.join(root, d))) if os.path.isdir(root) else []
    left = [d for d in present if d not in imported]
    for directory in imported:
        files = []
        for rel, path in go_files(core, under=f"extras/{directory}"):
            with open(path, encoding="utf-8") as f:
                files.append((rel, f.read()))
        keys = {k for rel, text in files if rel.count("/") == 2 for k in EXTRA_KEY.findall(text)}
        if len(keys) != 1:
            print(f"extras/{directory} is compiled in and declares {sorted(keys) or 'no'} `const Key` - "
                  "the scan cannot tell which key values.yaml names it by", file=sys.stderr)
            sys.exit(2)
        extra = Extra(keys.pop(), directory)
        scan_extra_files(extra, files)
        extras[extra.key] = extra
    return extras, left


def compare_extras(extras, needs):
    """(unlisted, unasked, unknown): an extra's requests the list does not grant
    it, lines and `extras:` names no request of that extra's accounts for, and
    keys the list names that the binary does not compile in."""
    own, uses = defaultdict(dict), defaultdict(list)
    unknown = set()
    for need in needs:
        sw = need["switch"]
        if sw.startswith("extras."):
            key = sw.removeprefix("extras.")
            for verb in need["verbs"]:
                own[key][(need["group"], need["resource"], verb)] = need
            if key not in extras:
                unknown.add(key)
        for key in need.get("extras") or []:
            uses[key].append(need)
            if key not in extras:
                unknown.add(key)
    used = lambda key: {(n["group"], n["resource"], v) for n in uses[key] for v in n["verbs"]}
    unlisted, unasked = [], []
    for key, extra in sorted(extras.items()):
        for t in sorted(extra.found):
            if t not in own[key] and t not in used(key):
                unlisted.append((key, t, extra.found[t]))
    for key in sorted(own):
        for t, need in sorted(own[key].items()):
            if key in extras and t not in extras[key].found:
                unasked.append((key, t, need["switch"]))
    for key in sorted(uses):
        for need in uses[key]:
            if key in extras and not any((need["group"], need["resource"], v) in extras[key].found for v in need["verbs"]):
                unasked.append((key, (need["group"], need["resource"], "/".join(need["verbs"])), f"{need['switch']}, extras: [{key}]"))
    return unlisted, unasked, sorted(unknown)


def derived(scan):
    """(requests, choices): every request the source makes, mapped to where;
    and the writes the source can make on any listed kind, of which the list
    may grant a subset."""
    requests = defaultdict(set, {k: set(v) for k, v in scan.found.items()})
    choices = defaultdict(set)

    for (group, resource), where in scan.native.items():
        for verb in ("get", "list"):
            choices[(group, resource, verb)].add(where)
    for _, _, where in scan.dynamic.get("listed-get", ()):
        for group, resource in scan.listed:
            requests[(group, resource, "get")].add(where)
    for rel, verb, where in scan.dynamic.get("file-gvrs", ()):
        for group, resource in scan.file_gvrs[rel]:
            requests[(group, resource, verb)].add(where)
    for _, verb, where in scan.dynamic.get("custom-resources", ()):
        requests[("*", "*", verb)].add(where)
    if scan.dynamic.get("writes"):
        for verb, sub in scan.write_verbs:
            if sub == "eviction":
                requests[("", "pods/eviction", verb)].add("internal/edit, internal/actions")
            elif not sub:
                for group, resource in scan.listed:
                    choices[(group, resource, verb)].add("internal/edit, internal/actions")
                # Delete takes its kind at run time, from whatever the drawer
                # shows - custom resources and kinds with no list page
                # included - so `delete` on every kind (rbac.deleteAll) is a
                # choice the source offers. Only `delete`: the editor's patch
                # and create are not offered on every kind by this list.
                if verb == "delete":
                    choices[("*", "*", verb)].add("internal/edit, internal/actions")
    return requests, choices


def compare(requests, choices, needs):
    """(unlisted, unasked): requests the source makes that the list lacks, and
    lines in the list the source never asks for."""
    listed = {}
    for need in needs:
        if need["switch"].startswith("extras."):
            continue  # an extra's own grant: compare_extras
        for verb in need["verbs"]:
            listed[(need["group"], need["resource"], verb)] = need
    unlisted = sorted(k for k in requests if k not in listed)
    unasked = sorted((k, n) for k, n in listed.items() if k not in requests and k not in choices)
    return unlisted, unasked


def name(t):
    group, resource, verb = t
    return f"{verb} {group}/{resource}" if group else f"{verb} {resource}"


# Single lines a change to the console could add, each a request the list does
# not carry. The scan must refuse every one: by finding a request the list
# lacks, or by refusing a shape it cannot place.
PROBES = [
    ("a typed watch", 'x := c.CoreV1().Pods(ns).Watch(ctx, opts)\n'),
    ("a kind the console does not list", 'x := c.AppsV1().ControllerRevisions(ns).List(ctx, opts)\n'),
    ("nested parentheses", 'x := c.CoreV1().Pods(raw.GetNamespace()).Watch(ctx, opts)\n'),
    ("a namespaced client held in a variable", 'pods := c.CoreV1().Pods(ns)\nw, err := pods.Watch(ctx, opts)\n'),
    ("a dynamic call on an inline resource",
     'l, err := dyn.Resource(schema.GroupVersionResource{Group: "apps", Version: "v1", Resource: "controllerrevisions"}).Namespace(ns).List(ctx, opts)\n'),
    ("a raw path to one object's metrics",
     'raw, err := rest.Get().AbsPath("/apis/metrics.k8s.io/v1beta1/namespaces/"+ns+"/pods/"+name).DoRaw(ctx)\n'),
    ("a watch through list options", 'l, err := c.CoreV1().Pods(ns).List(ctx, metav1.ListOptions{Watch: true})\n'),
    ("a raw REST request on a new subresource", 'r := c.CoreV1().RESTClient().Post().Resource("pods").Name(p).SubResource("attach")\n'),
    ("a typed raw patch on a new subresource",
     'r := c.CoreV1().RESTClient().Patch(types.JSONPatchType).Resource("pods").Name(p).SubResource("attach")\n'),
    ("a dynamic call on a resource known only at run time", 'l, err := dyn.Resource(somethingElse).List(ctx, opts)\n'),
]


# Extra files a change to an extra could add, each a request the list does
# not grant it. The extras' scan must refuse every one.
EXTRA_PROBES = [
    ("a ListQuery on a resource nothing grants",
     'var revisionsGVR = schema.GroupVersionResource{Group: "apps", Version: "v1", Resource: "controllerrevisions"}\n'
     'func f(h extension.Host) { h.List(r, c, extension.ListQuery{GVR: revisionsGVR}) }\n'),
    ("a ListQuery on an expression the scan cannot place",
     'func f(h extension.Host) { h.List(r, c, extension.ListQuery{GVR: somewhere.gvr}) }\n'),
    ("crd.GVR() in a file naming no custom resource",
     'func f(h extension.Host) { h.List(r, c, extension.ListQuery{GVR: crd.GVR()}) }\n'),
    ("crd.GVR() in a function naming no kind, beside one that does",
     'const KustomizationKind = "kustomizations.kustomize.toolkit.fluxcd.io"\n'
     'func g() string { return "Flux, serving " + KustomizationKind }\n'
     'func f(h extension.Host) { h.List(r, c, extension.ListQuery{GVR: crd.GVR()}) }\n'),
    ("a Host method the scan does not know",
     'func f(h extension.Host) { h.Exec(r, c, "ns", "pod") }\n'),
    ("an unknown Host method after a string spelling a call",
     'func f(h extension.Host) { s := "h.push(1)"; h.Exec(r, c, "ns", "pod") }\n'),
    ("an unknown Host method beside a function whose h is a loop variable",
     'func g(xs []counted) { for _, h := range xs { h.release() } }\n'
     'func f(h extension.Host) { h.Exec(r, c, "ns", "pod") }\n'),
    ("an unknown Host method on an alias of a Host field",
     'type x struct{ host extension.Host }\n'
     'func (e *x) f() { host := e.host; host.Exec(r, c, "ns", "pod") }\n'),
    ("an unknown Host method on a var alias of a Host field",
     'type x struct{ host extension.Host }\n'
     'func (e *x) f() { var host = e.host; host.Exec(r, c, "ns", "pod") }\n'),
    ("an unknown Host method on an alias taken in a multiple assignment",
     'type x struct{ host extension.Host }\n'
     'func (e *x) f() { host, ok := e.host, true; _ = ok; host.Exec(r, c, "ns", "pod") }\n'),
    ("an unknown Host method on an alias under another name",
     'type x struct{ host extension.Host }\n'
     'func (e *x) f() { c := e.host; c.Exec(r, c, "ns", "pod") }\n'),
    ("an alias taken in an if's init",
     'type x struct{ host extension.Host }\n'
     'func (e *x) f() { if host := e.host; host != nil { host.Reveal(r, c, "ns", "s", "k") } }\n'),
    ("an alias with a comment at the end of its line",
     'type x struct{ host extension.Host }\n'
     'func (e *x) f() {\n\thost := e.host // why\n\thost.Reveal(r, c, "ns", "s", "k")\n}\n'),
    ("an alias in a nested function",
     'type x struct{ host extension.Host }\n'
     'func (e *x) f() { run := func() { host := e.host; host.Reveal(r, c, "ns", "s", "k") }; run() }\n'),
    ("an alias under another name in an if's init",
     'type x struct{ host extension.Host }\n'
     'func (e *x) f() { if c := e.host; c != nil { c.Reveal(r, c, "ns", "s", "k") } }\n'),
    ("an alias under another name with a comment",
     'type x struct{ host extension.Host }\n'
     'func (e *x) f() {\n\tc := e.host // why\n\tc.Reveal(r, c, "ns", "s", "k")\n}\n'),
    ("an alias of an alias",
     'type x struct{ host extension.Host }\n'
     'func (e *x) f() { c := e.host; d := c; d.Reveal(r, c, "ns", "s", "k") }\n'),
    ("an alias in parentheses",
     'type x struct{ host extension.Host }\n'
     'func (e *x) f() { c := (e.host); c.Reveal(r, c, "ns", "s", "k") }\n'),
    ("an alias through a dereferenced receiver",
     'type x struct{ host extension.Host }\n'
     'func (e *x) f() { c := (*e).host; c.Reveal(r, c, "ns", "s", "k") }\n'),
    ("an alias of a parameter",
     'func f(host extension.Host) { c := host; c.Reveal(r, c, "ns", "s", "k") }\n'),
    ("an alias through a nested field",
     'type deps struct{ host extension.Host }\ntype x struct{ deps deps }\n'
     'func (e *x) f() { c := e.deps.host; c.Reveal(r, c, "ns", "s", "k") }\n'),
    ("a type assertion to the exec streamer",
     'func f(h extension.Host) { s, ok := h.(extension.ExecStreamer); _ = ok; s.ExecStream(r, c, q, w, 1) }\n'),
    ("a getter returning the Host",
     'type x struct{ host extension.Host }\nfunc (e *x) get() extension.Host { return e.host }\n'),
    ("a method value of the Host",
     'type x struct{ host extension.Host }\nfunc (e *x) f() { g := e.host.Reveal; g(r, c, "ns", "s", "k") }\n'),
    ("a type switch on the Host",
     'type x struct{ host extension.Host }\nfunc (e *x) f() { switch v := e.host.(type) { case nil: _ = v } }\n'),
    ("a package-level alias of the Host",
     'type x struct{ host extension.Host }\nvar global = registry.host\nfunc f() {}\n'),
    ("an embedded Host",
     'type x struct{ extension.Host }\nfunc (e *x) f() { e.Reveal(r, c, "ns", "s", "k") }\n'),
    ("an alias before a block comment",
     'type x struct{ host extension.Host }\n'
     'func (e *x) f() {\n\thost := e.host /* the console */\n\thost.Reveal(r, c, "ns", "s", "k")\n}\n'),
    ("a Host field after a backtick rune",
     'var tick = \'`\'\n\ntype x struct {\n\thost extension.Host\n\tname string `json:"name"`\n}\n'
     'func (e *x) f() { e.host.Reveal(r, c, "ns", "s", "k") }\n'),
    ("a Host field called in another file",
     'type x struct{ host extension.Host }\n'
     '\n#FILE\n'
     'func (e *x) f() { e.host.Reveal(r, c, "ns", "s", "k") }\n'),
    ("a Host field called where a local has its name",
     'type x struct{ host extension.Host }\n'
     'func (e *x) f(host string) { _ = host; e.host.Reveal(r, c, "ns", "s", "k") }\n'),
    ("grouped Host parameters",
     'func f(x int, a, b extension.Host) { a.Reveal(r, c, "ns", "s", "k") }\n'),
    ("a Host field in parentheses",
     'type x struct{ host extension.Host }\n'
     'func (e *x) f() { (e.host).Reveal(r, c, "ns", "s", "k") }\n'),
    ("a type assertion called at once",
     'type x struct{ host extension.Host }\n'
     'func (e *x) f() { e.host.(extension.ExecStreamer).ExecStream(r, c, q, w, 1) }\n'),
    ("an alias beside a composite literal",
     'type x struct{ host extension.Host }\n'
     'func (e *x) f() {\n\tkeys, host := []string{"a"}, e.host\n\t_ = keys\n\thost.Reveal(r, c, "ns", "s", "k")\n}\n'),
    ("an alias in an else if's init",
     'type x struct{ host extension.Host }\n'
     'func (e *x) f(ok bool) { if ok { } else if c := e.host; c != nil { c.Reveal(r, c, "ns", "s", "k") } }\n'),
    ("an alias in a switch's init",
     'type x struct{ host extension.Host }\n'
     'func (e *x) f() { switch c := e.host; { default: c.Reveal(r, c, "ns", "s", "k") } }\n'),
    ("an alias in a for's init",
     'type x struct{ host extension.Host }\n'
     'func (e *x) f() { for c := e.host; c != nil; { c.Reveal(r, c, "ns", "s", "k"); break } }\n'),
    ("a pod forwarder parameter",
     'func f(p extension.PodForwarder) { p.ForwardPod(r, c, "ns", "p", 8080) }\n'),
    ("a pointer to the Host",
     'type x struct{ host *extension.Host }\n'
     'func (e *x) f() { c := e.host; c.Reveal(r, c, "ns", "s", "k") }\n'),
    ("a package-level alias after a function",
     'type x struct{ host extension.Host }\n'
     'func g() {}\n\nvar c = reg.host\n\nfunc f() { c.Reveal(r, c, "ns", "s", "k") }\n'),
    ("a package-level alias in a var group",
     'type x struct{ host extension.Host }\n'
     'func g() {}\n\nvar (\n\tn = 1\n\tc = reg.host\n)\n'),
    ("an interface of the extra's own with a Host method",
     'type secrets interface {\n\tConfiguredSecret(r *http.Request) ([]byte, error)\n}\n'
     'type x struct{ s secrets }\nfunc (e *x) f() { e.s.ConfiguredSecret(r) }\n'),
    ("a typed write", 'func f(c kubernetes.Interface) { c.CoreV1().Secrets(ns).Delete(ctx, n, opts) }\n'),
]


# Probes the scan must refuse by not placing them, rather than by crediting a
# request to the probe: a request credited is the very mistake they test for.
MUST_BE_UNPLACED = {"crd.GVR() in a file naming no custom resource",
                    "crd.GVR() in a function naming no kind, beside one that does",
                    "a package-level alias after a function",
                    "a package-level alias in a var group",
                    "an interface of the extra's own with a Host method",
                    "a getter returning the Host",
                    "a method value of the Host",
                    "a type switch on the Host",
                    "a package-level alias of the Host",
                    "an embedded Host",
                    }

# Probes the scan must refuse by following the Host to the call and crediting
# its request, with nothing left unplaced: refusing them some other way would
# pass without the alias having been followed.
MUST_BE_FOLLOWED = {
    "an alias before a block comment",
    "a Host field after a backtick rune",
    "a Host field called in another file",
    "a Host field called where a local has its name",
    "grouped Host parameters",
    "a Host field in parentheses",
    "a type assertion called at once",
    "an alias beside a composite literal",
    "an alias in an else if's init",
    "an alias in a switch's init",
    "an alias in a for's init",
    "a pod forwarder parameter",
    "a pointer to the Host",
    "an alias taken in an if's init",
    "an alias with a comment at the end of its line",
    "an alias in a nested function",
    "an alias under another name in an if's init",
    "an alias under another name with a comment",
    "an alias of an alias",
    "an alias in parentheses",
    "an alias through a dereferenced receiver",
    "an alias of a parameter",
    "an alias through a nested field",
    "a type assertion to the exec streamer",
    "an unknown Host method on an alias of a Host field",
    "an unknown Host method on a var alias of a Host field",
    "an unknown Host method on an alias taken in a multiple assignment",
    "an unknown Host method on an alias under another name",
}

# What a followed probe must be credited with, where its method is not Reveal.
MUST_FIND = {
    "a pod forwarder parameter": ("", "pods/portforward", "create"),
    "a type assertion called at once": ("", "pods/exec", "create"),
}


def probe_files(text):
    """A probe's files: its text cut at #FILE lines, each a file of one package."""
    return [(f"extras/probe/probe{i}.go", "package probe\n\n" + part)
            for i, part in enumerate(text.split("\n#FILE\n"))]


# Extra files the scan must read as asking for nothing: a name `h` that is not
# the Host, and a Host only handed on. Neither is refused nor credited.
EXTRA_CLEAN = [
    ("a loop variable named h", 'func g(xs []counted) { for _, h := range xs { h.release() } }\n'),
    ("a local h returned", 'func g() Histogram { h := Histogram{}; h.Rows = nil; return h }\n'
     'func f(h extension.Host) { _ = h }\n'),
    ("a Host handed on", 'type x struct{ h extension.Host }\n'
     'func f(h extension.Host) *x { return &x{h: h} }\nfunc g(h extension.Host) { run(h, 1) }\n'),
]


def self_test_extras(extras, needs):
    """Prove the extras' comparison refuses a list that grants an extra too
    little, a line or an `extras:` name nobody asks for, and an unknown key;
    and that the extras' scan refuses each probe."""
    if not extras:
        raise SystemExit("the console compiles in no extra, so the extras' self-test has nothing to remove")
    key = sorted(extras)[0]
    probe = sorted(extras[key].found)[0]
    less = []
    for n in needs:
        if n["switch"] == f"extras.{key}" or key in (n.get("extras") or []):
            if any((n["group"], n["resource"], v) == probe for v in n["verbs"]):
                if n["switch"] == f"extras.{key}":
                    n = dict(n, verbs=[v for v in n["verbs"] if (n["group"], n["resource"], v) != probe])
                else:
                    n = dict(n, extras=[k for k in n["extras"] if k != key])
        less.append(n)
    unlisted, _, _ = compare_extras(extras, less)
    if not any(k == key and t == probe for k, t, _ in unlisted):
        raise SystemExit(f"the comparison accepted a list that does not grant {key} its {name(probe)}")
    more = needs + [
        {"switch": f"extras.{key}", "group": "apps", "resource": "controllerrevisions", "verbs": ["list"], "source": "self-test"},
        {"switch": "rbac.exec", "group": "", "resource": "pods/attach", "verbs": ["create"], "extras": [key], "source": "self-test"},
        {"switch": "extras.no-such-extra", "group": "", "resource": "pods", "verbs": ["list"], "source": "self-test"},
    ]
    _, unasked, unknown = compare_extras(extras, more)
    if len([u for u in unasked if u[1][1] in {"controllerrevisions", "pods/attach"}]) != 2 or "no-such-extra" not in unknown:
        raise SystemExit(f"the comparison accepted a line, an extras: name or a key nobody asks for: {unasked} {unknown}")

    for label, text in EXTRA_PROBES:
        extra = Extra("probe", "probe")
        scan_extra_files(extra, probe_files(text))
        unlisted, _, _ = compare_extras({"probe": extra}, needs)
        if not extra.unplaced and not unlisted:
            raise SystemExit(f"the extras' scan accepted {label}")
        if label in MUST_BE_UNPLACED and (not extra.unplaced or extra.found):
            raise SystemExit(f"the extras' scan read {label} as {sorted(extra.found)} rather than refusing to place it")
        if label in MUST_BE_FOLLOWED and (extra.unplaced or not extra.found):
            raise SystemExit(f"the extras' scan did not follow {label} to its call: found {sorted(extra.found)}, "
                             f"unplaced {extra.unplaced}")
        if label in MUST_FIND and MUST_FIND[label] not in extra.found:
            raise SystemExit(f"the extras' scan read {label} as {sorted(extra.found)}, without {MUST_FIND[label]}")
    for label, text in EXTRA_CLEAN:
        extra = Extra("probe", "probe")
        scan_extra_files(extra, [("extras/probe/probe.go", "package probe\n\n" + text)])
        if extra.unplaced or extra.found:
            raise SystemExit(f"the extras' scan read {label} as {sorted(extra.found)} {extra.unplaced}, not as nothing")
    print(f"ok    self-test - a list not granting {key} its {name(probe)} refused, a line, an extras: name and a key "
          f"nobody asks for refused, {len(EXTRA_PROBES)} probe files refused by the extras' scan and "
          f"{len(EXTRA_CLEAN)} read as nothing")
    print()


def self_test(requests, choices, needs):
    """Prove the comparison refuses a list that names too little or too much,
    and that the scan refuses each probe."""
    probe = ("", "pods", "list")
    assert probe in requests, "the source makes no `list pods`, so the self-test has nothing to remove"
    less = [dict(n, verbs=[v for v in n["verbs"] if (n["group"], n["resource"], v) != probe]) for n in needs]
    unlisted, _ = compare(requests, choices, less)
    if probe not in unlisted:
        raise SystemExit("the comparison accepted a list without `list pods`, which the console makes")
    more = needs + [{"switch": "rbac.read", "group": "", "resource": "pods", "verbs": ["watch"], "source": "self-test"},
                    {"switch": "rbac.write", "group": "apps", "resource": "deployments/scale", "verbs": ["patch"], "source": "self-test"},
                    {"switch": "rbac.write", "group": "", "resource": "pods", "verbs": ["update"], "source": "self-test"},
                    {"switch": "rbac.deleteAll", "group": "*", "resource": "*", "verbs": ["patch"], "source": "self-test"}]
    _, unasked = compare(requests, choices, more)
    if len([k for k, n in unasked if n["source"] == "self-test"]) != 4:
        raise SystemExit(f"the comparison accepted a list asking for watch, a scale subresource, update "
                         f"or a write other than delete on every kind: {unasked}")

    for label, line in PROBES:
        scan = Scan()
        scan_file(scan, "internal/probe/probe.go", "package probe\n\n" + line)
        found, _ = derived(scan)
        unlisted, _ = compare(found, {}, needs)
        if not scan.unplaced and not unlisted:
            raise SystemExit(f"the scan accepted {label}: {line.strip()}")
    print(f"ok    self-test - a list missing a request refused, one naming watch, */scale, update and patch on every kind refused, "
          f"and {len(PROBES)} probe lines refused by the scan")
    print()


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--core", required=True, help="a checkout of thonicdev/kubetower")
    parser.add_argument("--needs", default=NEEDS)
    parser.add_argument("--print", action="store_true", help="print every request found, with where")
    parser.add_argument("--self-test", action="store_true")
    args = parser.parse_args()

    with open(args.needs, encoding="utf-8") as f:
        doc = yaml.safe_load(f) or {}
    needs = doc.get("needs") or []
    if not needs:
        print(f"{args.needs} lists nothing - there is nothing to compare", file=sys.stderr)
        sys.exit(2)

    scan = scan_core(args.core)
    requests, choices = derived(scan)
    extras, left = scan_extras(args.core)
    commit = (doc.get("derivedFrom") or {}).get("commit", "?")
    print(f"read {scan.files} Go files of the console (the list says {commit}); "
          f"{len(scan.listed)} list pages, {len(requests)} requests, "
          f"{len(choices)} writes the chart may choose from")

    for key, extra in sorted(extras.items()):
        print(f"read extras/{extra.directory} as the extra {key!r}: {len(extra.found)} requests")
    for directory in left:
        print(f"note  extras/{directory} is not compiled into cmd/kubetower, and was not read")

    if args.self_test:
        self_test(requests, choices, needs)
        self_test_extras(extras, needs)

    if args.print:
        for t in sorted(requests):
            print(f"        {name(t):70} {', '.join(sorted(requests[t])[:3])}")
        for key, extra in sorted(extras.items()):
            print(f"      the extra {key!r}:")
            for t in sorted(extra.found):
                print(f"        {name(t):70} {', '.join(sorted(extra.found[t])[:3])}")

    ok = True
    missing_kinds = sorted(scan.kinds - {r for _, r in scan.listed})
    if missing_kinds:
        ok = False
        print(f"FAIL  the kinds table names {missing_kinds}, and no list page asks for them - the scan is behind the source")
    if scan.unplaced:
        ok = False
        print(f"FAIL  {len(scan.unplaced)} site(s) this scan cannot read, and which no table in it places:")
        for where, what in scan.unplaced:
            print(f"        {where}  {what}")

    unmet = sorted(set(HANDED_CLIENT) - scan.handed)
    if unmet:
        ok = False
        print(f"FAIL  HANDED_CLIENT names {len(unmet)} call(s) the console no longer makes - the table is behind the source:")
        for rel, callee in unmet:
            print(f"        {rel}  {callee}")

    unlisted, unasked = compare(requests, choices, needs)
    print(f"{'FAIL' if unlisted else 'ok  '}  every request the console makes is in {args.needs}"
          + (f" - {len(unlisted)} missing" if unlisted else ""))
    for t in unlisted:
        print(f"        not in the list: {name(t)}  ({', '.join(sorted(requests[t])[:2])})")
    print(f"{'FAIL' if unasked else 'ok  '}  every line in the list is a request the console makes"
          + (f" - {len(unasked)} it never makes" if unasked else ""))
    for t, need in unasked:
        print(f"        never asked for: {name(t)}  ({need['switch']})")
    ok = ok and not unlisted and not unasked

    stale = sorted({t for t, _ in HOST_METHODS.items() for t in _} - set(requests))
    if stale:
        ok = False
        print(f"FAIL  HOST_METHODS expands a Host method to {len(stale)} request(s) the console's own code no longer makes - "
              "the table is behind the source:")
        for t in stale:
            print(f"        {name(t)}")
    unplaced = [u for e in extras.values() for u in e.unplaced]
    if unplaced:
        ok = False
        print(f"FAIL  {len(unplaced)} site(s) in the extras this scan cannot read:")
        for where, what in unplaced:
            print(f"        {where}  {what}")
    e_unlisted, e_unasked, unknown = compare_extras(extras, needs)
    print(f"{'FAIL' if e_unlisted else 'ok  '}  every request an extra makes is granted to it in {args.needs}"
          + (f" - {len(e_unlisted)} missing" if e_unlisted else ""))
    for key, t, where in e_unlisted:
        print(f"        not granted to {key}: {name(t)}  ({', '.join(sorted(where)[:2])})")
    print(f"{'FAIL' if e_unasked else 'ok  '}  every line for an extra is a request that extra makes"
          + (f" - {len(e_unasked)} it never makes" if e_unasked else ""))
    for key, t, where in e_unasked:
        print(f"        {key} never asks for: {name(t)}  ({where})")
    if unknown:
        print(f"FAIL  the list names extras the console does not compile in: {unknown}")
    ok = ok and not e_unlisted and not e_unasked and not unknown
    sys.exit(0 if ok else 1)


if __name__ == "__main__":
    main()
