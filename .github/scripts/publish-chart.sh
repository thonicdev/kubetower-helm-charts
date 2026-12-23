#!/usr/bin/env bash
# Package the chart, push it to an OCI registry, and read it back.
#
#   bash .github/scripts/publish-chart.sh <tag> <oci-repository> [options]
#
#     --plain-http          talk to the registry without TLS (CI's own registry)
#     --allow-placeholder   publish while appVersion is the placeholder (CI's dry run only)
#     --on-branch <ref>     refuse unless the commit being published is on <ref>
#
#   bash .github/scripts/publish-chart.sh kubetower-0.3.0 oci://ghcr.io/thonicdev/charts --on-branch origin/main
#
# release.yml runs it on a chart tag, against ghcr.io. chart.yml runs the same
# file on every pull request against a throwaway registry on the runner, with
# --plain-http, so the steps a release takes are the steps CI has run - not a
# copy of them that drifts.
#
# It refuses, before anything is pushed:
#
#   - a tag that is not `kubetower-<version>` for the version in Chart.yaml. A
#     published version cannot be taken back, so a typo in a tag must stop here;
#   - with --on-branch, a commit that is not on that branch: a tag pushed on a
#     side branch would otherwise publish code nobody merged;
#   - the placeholder appVersion. While appVersion is 0.0.0-dev the chart
#     refuses to render without image.tag, so a published copy would install
#     nothing by default. --allow-placeholder lifts this for CI's dry run only;
#   - a role derived from another console than the one it installs. The role
#     grants exactly what console-needs.yaml lists, and the list was read from
#     the console at `derivedFrom.commit`. The console's tag <appVersion>,
#     bare semver with no leading `v` (`0.1.0-rc.1`), must be that commit,
#     read from the console's repository - so a console that asks for
#     something new cannot ship with a chart whose role refuses it. A readable
#     repository with no tag <appVersion> is refused as well; a tag with a
#     leading `v` is not that tag;
#   - a console repository that cannot be read for any reason other than a
#     missing credential: a name that does not resolve, a server error, a
#     rate limit, a timeout. Each of those is a release that could have been
#     checked and was not, so it stops here, with git's answer shown;
#   - but NOT the missing-credential answer itself. While the console's
#     repository is private, a run holding no credential for it is answered
#     "could not read Username" (HTTP 401 with no credential to offer), and
#     this repository holds no credential on purpose. Only that answer: a 403,
#     or a credential offered and rejected ("Authentication failed"), is not
#     the state this job runs in, and is refused like any other failure. The tie then cannot be checked, so it is not
#     claimed: the run warns, names the commit the role was derived from, and
#     publishes. The warning goes to the log, to an annotation in GitHub
#     Actions, and to the job summary through release.yml. Whoever pushes the
#     chart tag is the check in that case: derivedFrom.commit must be the
#     commit their console tag names. GitHub gives the same answer for a
#     repository that does not exist, so a typo in CONSOLE_REPO would look
#     the same - which is why its default is a constant here, reviewed like
#     any other line;
#   - an appVersion that is not a semantic version (MAJOR.MINOR.PATCH, with an
#     optional -prerelease): while the tag cannot be read it is the only check
#     appVersion gets, and the published chart's default image tag is it;
#   - a version the registry already holds. An OCI tag can be moved, so a
#     re-run, or a tag deleted and pushed again elsewhere, would silently
#     replace what `--version` resolves to. Only an explicit "not found" from
#     the registry counts as absent; any other answer stops the run.
#
# The registry now and then loses a manifest between taking it and tagging it,
# and the push ends on `failed to perform "Tag" on destination: ... not found`.
# That answer alone is tried again, three pushes in all, and each time only once
# the registry has said again that it does not hold the version. When it does
# hold it, the comparison below says whether it is this chart.
#
# After the push it pulls the chart back, compares it byte for byte with the
# package it pushed, and renders the pulled copy. Whether a stranger can read
# it is .github/scripts/read-chart-anonymously.sh's question, asked after the
# login is gone.
#
# CHART_DIR (default charts/kubetower) and CONSOLE_REPO (default the console's
# GitHub repository) exist so that CI can prove the refusals on a copy.
#
# The registry login is the caller's: this script holds no credential.
set -euo pipefail

usage() { echo "usage: $0 <tag> <oci-repository> [--plain-http] [--allow-placeholder] [--on-branch <ref>]" >&2; exit 2; }
[ $# -ge 2 ] || usage
tag=$1 repo=${2%/}; shift 2
plain=() allow_placeholder=false on_branch=
while [ $# -gt 0 ]; do
  case $1 in
    --plain-http) plain=(--plain-http) ;;
    --allow-placeholder) allow_placeholder=true ;;
    --on-branch) [ $# -ge 2 ] || usage; on_branch=$2; shift ;;
    *) usage ;;
  esac
  shift
done
case $repo in oci://*) ;; *) echo "the repository must be an oci:// reference, not $repo" >&2; exit 2 ;; esac

chart=${CHART_DIR:-charts/kubetower}
console=${CONSOLE_REPO:-https://github.com/thonicdev/kubetower}
field() { sed -n "s/^$1:[[:space:]]*//p" "$chart/Chart.yaml" | tr -d '"' | head -n1; }
name=$(field name)
version=$(field version)
app=$(field appVersion)
[ -n "$name" ] && [ -n "$version" ] || { echo "could not read the chart's name and version from $chart/Chart.yaml" >&2; exit 2; }

if [ "$tag" != "$name-$version" ]; then
  echo "REFUSED: the tag is $tag, and Chart.yaml says $name $version - tag $name-$version, or change the version first" >&2
  exit 1
fi

if [ -n "$on_branch" ]; then
  head=$(git rev-parse HEAD)
  if ! git merge-base --is-ancestor "$head" "$on_branch"; then
    echo "REFUSED: $head is not on $on_branch - a chart is published only from a commit that was merged" >&2
    exit 1
  fi
fi

semver='^(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)(-[0-9A-Za-z-]+(\.[0-9A-Za-z-]+)*)?$'
if ! printf '%s\n' "$app" | grep -qE "$semver"; then
  echo "REFUSED: appVersion is \"$app\", which is not a semantic version (MAJOR.MINOR.PATCH, optionally -prerelease). It is the published chart's default image tag, so a typo would install an image no registry holds" >&2
  exit 1
fi

if [ "$app" = 0.0.0-dev ]; then
  if [ "$allow_placeholder" != true ]; then
    echo "REFUSED: appVersion is the 0.0.0-dev placeholder, which names no image; the published chart would refuse to render without image.tag. Set appVersion to a released console version first" >&2
    exit 1
  fi
else
  derived=$(sed -n 's/^[[:space:]]*commit:[[:space:]]*//p' "$chart/console-needs.yaml" | head -n1)
  [ -n "$derived" ] || { echo "REFUSED: $chart/console-needs.yaml names no derivedFrom commit" >&2; exit 1; }
  # LC_ALL=C keeps git's answer in one language. The line matched below is
  # not translated by git today; this keeps it so.
  if ! refs=$(LC_ALL=C GIT_TERMINAL_PROMPT=0 timeout 60 git ls-remote "$console" "refs/tags/$app" "refs/tags/$app^{}" 2>&1); then
    # Only the missing-credential answer is let through. Anything else - DNS,
    # a 5xx, a rate limit, the 60 s timeout (exit 124, often with no output) -
    # is a check that could have run, so it refuses rather than publishing a
    # version that can never be taken back.
    if ! printf '%s\n' "$refs" | grep -qE 'could not read (Username|Password)'; then
      echo "REFUSED: the console's tag $app could not be read from $console, and the answer was not the missing-credential one, so this release could have been checked and was not. Run it again once the console's repository answers. git said:" >&2
      printf '%s\n' "${refs:-(nothing; the read was stopped after 60 s)}" | sed 's/^/    /' >&2
      exit 1
    fi
    # Unreadable is not the answer "no such tag" or "another commit": nothing
    # was compared, so the run says so and records the commit it was given.
    tie="the role is NOT tied to the console: its tag $app could not be read from $console, so nothing shows that tag is $derived, the commit console-needs.yaml was derived from"
    echo "WARNING: $tie. Publishing anyway, with derivedFrom.commit $derived as committed. The console's repository answered:" >&2
    printf '%s\n' "$refs" | sed 's/^/    /' >&2
    [ "${GITHUB_ACTIONS:-}" != true ] || echo "::warning title=Role not tied to the console's tag::$tie" >&2
  else
    # An annotated tag's own object, then the commit it points at (^{}): the commit wins.
    tagged=$(printf '%s\n' "$refs" | awk -v p="refs/tags/$app^{}" '$2 == p {print $1}')
    [ -n "$tagged" ] || tagged=$(printf '%s\n' "$refs" | awk -v p="refs/tags/$app" '$2 == p {print $1}')
    [ -n "$tagged" ] || { echo "REFUSED: the console has no tag $app at $console - appVersion must name a released console" >&2; exit 1; }
    if [ "$tagged" != "$derived" ]; then
      echo "REFUSED: the console's tag $app is $tagged, and console-needs.yaml was derived from $derived. Re-run test/derive-needs.py at $tagged, move derivedFrom to it, then tag again" >&2
      exit 1
    fi
    tie="the role is tied to the console: its tag $app is $derived, the commit console-needs.yaml was derived from"
  fi
fi

tried=
# held: 0 when the registry holds this version, 1 when it says it does not. Any
# other answer stops the run.
held() {
  local out
  if out=$(helm show chart "$repo/$name" --version "$version" "${plain[@]}" 2>&1); then return 0; fi
  # ": not found" at the end of the line, the reference the registry does not
  # hold: Helm 3.22 also says "basic credential not found", which is no answer.
  if ! printf '%s\n' "$out" | grep -qiE ': not found$|manifest unknown|name unknown|MANIFEST_UNKNOWN|NAME_UNKNOWN'; then
    echo "could not tell whether $repo/$name $version is already published, so nothing ${tried:+more }was pushed:" >&2
    printf '%s\n' "$out" | sed 's/^/    /' >&2
    exit 1
  fi
  return 1
}
if held; then
  echo "REFUSED: $repo/$name $version is already published, and a published version is never replaced. Bump the chart's version" >&2
  exit 1
fi

work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT
helm package "$chart" --destination "$work/out"
pkg="$work/out/$name-$version.tgz"
[ -f "$pkg" ] || { echo "helm package did not write $pkg" >&2; exit 1; }

for push in 1 2 3; do
  tried=1
  if helm push "$pkg" "$repo" "${plain[@]}" 2>&1 | tee "$work/push.log"; then break; fi
  grep -qE 'failed to perform "Tag" on destination: .*not found$' "$work/push.log" || exit 1
  if held; then echo "the registry holds $name $version all the same"; break; fi
  [ "$push" -lt 3 ] || { echo "the registry lost the chart three times, so nothing was published" >&2; exit 1; }
  echo "the registry lost the chart before tagging it; pushing it again"
  sleep "${PUSH_WAIT:-10}"
done

# Read it back. helm pull writes into the destination and does not create it.
mkdir -p "$work/back"
helm pull "$repo/$name" --version "$version" --destination "$work/back" "${plain[@]}" 2>&1 | tee "$work/pull.log"
digest=$(sed -n 's/^Digest:[[:space:]]*//p' "$work/pull.log")
[ -n "$digest" ] || { echo "the pull printed no digest - nothing says what the registry holds" >&2; exit 1; }
back="$work/back/$name-$version.tgz"
[ -f "$back" ] || { echo "the registry did not return $name $version" >&2; exit 1; }
if ! cmp -s "$pkg" "$back"; then
  echo "the chart pulled back from $repo differs from the package pushed" >&2
  exit 1
fi
got=$(helm show chart "$back" | sed -n 's/^version:[[:space:]]*//p' | tr -d '"')
[ "$got" = "$version" ] || { echo "the pulled chart says version $got, want $version" >&2; exit 1; }

# And it installs: the pulled copy renders, and its role is the one rendered
# from console-needs.yaml, which therefore shipped inside the package.
render=(--set image.tag=0.0.0-publish-check)
[ "$app" = 0.0.0-dev ] || render=()
helm template "$name" "$back" "${render[@]}" --show-only templates/rbac.yaml > "$work/role.yaml"
rules=$(grep -c 'apiGroups:' "$work/role.yaml" || true)
[ "$rules" -gt 0 ] || { echo "the pulled chart renders a ClusterRole with no rules" >&2; exit 1; }

echo "published $name $version to $repo/$name, digest $digest; pulled back identical, renders a ClusterRole of $rules rules"
[ -z "${tie:-}" ] || echo "$tie"
