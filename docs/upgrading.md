# Upgrading

Upgrade with `helm upgrade --reset-then-reuse-values` (Helm 3.14 or later), or
pass your values file again with `-f`. Plain `--reuse-values` keeps only the
values the previous release stored, so any key a newer chart adds is missing,
and the render comes out wrong or fails.

## To 0.14.0: console 0.14.0, whose Pod Debugging looks for Karpenter

Chart 0.14.0 installs console 0.14.0. No value is added or renamed.

The role gains one read, and only where `extras` names `pending`: `list` on
Karpenter's NodePools (`karpenter.sh`). Pod Debugging uses it to say whether
Karpenter runs in the cluster, for a pending pod no autoscaler spoke of. It also
looks for cluster-autoscaler's status ConfigMap, which `rbac.read`, on by
default, already grants.

What the console itself changes is in its
[changelog](https://github.com/thonicdev/kubetower/blob/0.14.0/CHANGELOG.md).

## To 0.13.0: console 0.13.0

Chart 0.13.0 installs console 0.13.0. The role grants what it did in chart
0.12.0, and no value is added or renamed.

KubeAdjust now lists the LimitRanges of a workload's namespace, to say when one
refuses the pods of a suggestion. `rbac.read`, on by default, already grants it.

What the console itself changes is in its
[changelog](https://github.com/thonicdev/kubetower/blob/0.13.0/CHANGELOG.md).

## To 0.12.0: console 0.12.0, whose KubeAdjust applies its suggestions

Chart 0.12.0 installs console 0.12.0. The role grants what it did in chart
0.11.1, and no value is added or renamed.

**KubeAdjust now writes.** With `extras` naming `kubeadjust` and `rbac.write` on,
somebody who may patch a workload can set the CPU and memory requests and limits
of its containers from KubeAdjust's page, after a dry run. Before, it only wrote
commands to copy. With `rbac.write` off, it still does.

What the console itself changes is in its
[changelog](https://github.com/thonicdev/kubetower/blob/0.12.0/CHANGELOG.md).

## To 0.11.1: console 0.11.1

Chart 0.11.1 installs console 0.11.1. The role grants what it did in chart
0.11.0, and no value is added or renamed.

What the console itself changes is in its
[changelog](https://github.com/thonicdev/kubetower/blob/0.11.1/CHANGELOG.md).

## To 0.11.0: console 0.11.0, without the applications page

**Start every application the page stopped before you upgrade.** Console 0.11.0
no longer has the applications page, and an application that is stopped stays
stopped. Once upgraded, start its workloads one by one:

- a Deployment or a StatefulSet with Scale, which offers the count it ran;
- a CronJob with Resume.

The annotation `kubetower.dev/stopped-replicas` says what each was before the
stop: `"0"` on a Deployment or a StatefulSet that was already at zero, `"true"`
on a CronJob that was already suspended. Scale does not take a count over 1000:
set it in the manifest editor.

`rbac.applications` is ignored: the role no longer grants the seven lists the
page read, nor `list` on `controllerrevisions` under `rbac.read` (`extras`
naming `kubeadjust` or `events` still grants it). A values file that sets it
still installs, and the notes say to take it out. A later chart removes the
value.

The console's ControllerRevisions list, which charts 0.9.0 to 0.10.2 let it read
by default, is refused unless `rbac.customResources` is on or `extras` names
`kubeadjust` or `events`.

What the console itself changes is in its
[changelog](https://github.com/thonicdev/kubetower/blob/0.11.0/CHANGELOG.md).

## To 0.10.2: console 0.10.2

Chart 0.10.2 installs console 0.10.2. The role grants what it did in chart
0.10.1, and no value is added or renamed.

What the console itself changes is in its
[changelog](https://github.com/thonicdev/kubetower/blob/0.10.2/CHANGELOG.md).

## To 0.10.1: console 0.10.1

Chart 0.10.1 installs console 0.10.1. The role grants what it did in chart
0.10.0, and no value is added or renamed.

What the console itself changes is in its
[changelog](https://github.com/thonicdev/kubetower/blob/0.10.1/CHANGELOG.md).

## To 0.10.0: console 0.10.0, the Kafka Explorer

Chart 0.10.0 installs console 0.10.0. With `extras` naming `kafka`, the role
grants `list` on Strimzi's Kafkas, KafkaNodePools, KafkaTopics and KafkaUsers.
Nothing else in the role changes: no Secret and no port-forward comes with the
name. Console 0.9.2 and older do not carry the page; they log the key and
ignore it.

`kafkaMessages`, `false` by default, opens the messages of the topics
([Kafka messages](extras.md#kafka-messages-kafkamessages)).

What the console itself changes is in its
[changelog](https://github.com/thonicdev/kubetower/blob/0.10.0/CHANGELOG.md).

## To 0.9.1: console 0.9.2

Chart 0.9.1 installs console 0.9.2. The role grants what it did in chart 0.9.0,
and no value is added or renamed. With `extras` naming `cnpg`, a cluster's page
now has a choice of database beside Connect where databases are declared, and
proposes a declared one first when the cluster's own is `app`. The page also reads CloudNativePG's
DatabaseRoles, which the chart's role already grants. With single sign-on, a
person who may list Databases but not DatabaseRoles sees that refusal on the
page.

What the console itself changes is in its
[changelog](https://github.com/thonicdev/kubetower/blob/0.9.2/CHANGELOG.md).

## To 0.9.0: console 0.9.1, the applications page, and the Runtime Inspector's tool container

Since console 0.6.0, new to whoever upgrades from chart 0.8.0 (console 0.5.0),
every extra page `extras` names is on, on every cluster, and under the server
profile Settings > Extra draws its switch read-only. There, who may use a page
that is on is the verb `use` on `extras.kubetower.dev/<key>`; with password sign-in the
person asked about is the chart's ServiceAccount, so bind the role to it
([Extra pages](extras.md)).

Chart 0.9.0 installs console 0.9.1 and adds `rbac.applications`, off by
default: `list` on the seven custom kinds the applications page reads (Gateway
API HTTPRoutes, cert-manager Certificates, CloudNativePG Clusters, Argo CD
Applications, Flux Kustomizations and HelmReleases, KEDA ScaledObjects). `rbac.read` now grants
`list` on `controllerrevisions`, which the page reads beside StatefulSets and
DaemonSets.

With `extras` naming `runtime`, the role grants that extra `patch` on
`pods/ephemeralcontainers` while `rbac.debug` is on, so the Runtime Inspector
can add its tool container (the kubetower-tools image) beside a container with
no shell or no JDK. `rbac.debug` stays off by default and is granted only with
`rbac.exec`: a release with `rbac.debug: false` gets no new grant.

**A plain `--reuse-values` upgrade fails**: the stored values have no
`rbac.applications`, and the render stops with `console-needs.yaml names the
switch "rbac.applications", which is not a value under rbac`. Nothing is
applied. Upgrade with `--reset-then-reuse-values`, or with your values file
(`-f`):

```bash
helm upgrade kubetower <chart> --version 0.9.0 --reset-then-reuse-values
```

To read the applications page's kinds, add `--set rbac.applications=true`.

**With several replicas**, the upgrade also moves Valkey from 9.1.2 to 9.2.2.
Its pod restarts, so everybody signed in through single sign-on is signed out.
A password session is not kept there, and goes on.

**Going back to chart 0.8.0**, on a release with a persistent volume: the
console converts the extra pages turned on in Settings at its first start, and
console 0.5.0 reads the converted file as nothing turned on. The original is
kept beside it. After the rollback, put it back and restart:

```bash
helm history kubetower -n kubetower      # the last revision on chart 0.8.0
helm rollback kubetower <revision> -n kubetower
kubectl -n kubetower rollout status deployment/kubetower
kubectl -n kubetower exec deployment/kubetower -- \
  cp /var/lib/kubetower/extras.per-cluster.json /var/lib/kubetower/extras.json
kubectl -n kubetower rollout restart deployment/kubetower
```

If nothing was ever changed in Settings > Extra, there is no copy and nothing
to put back.

## To 0.8.0: console 0.5.0, and three extras named on their reads

Chart 0.8.0 installs console 0.5.0. Its role grants `list` on
`controllerrevisions` to `events` and on CloudNativePG's `databaseroles` to
`cnpg`, each while `extras` names it, and records that the Argo CD column
reads ReplicaSets and Jobs, which `rbac.read` already grants. No value is
added or renamed: a plain upgrade works.

## To 0.7.0: debug containers, behind their own switch

Chart 0.7.0 installs console 0.3.0 and adds `rbac.debug` (`patch` on
`pods/ephemeralcontainers`), off by default and granted only with `rbac.exec`.
A release with `rbac.exec: true` gets no new grant on upgrade.

**A plain `--reuse-values` upgrade from 0.6.0 fails**: the stored values have
no `rbac.debug`, and the render stops with `console-needs.yaml names the
switch "rbac.debug", which is not a value under rbac`. Nothing is applied.
Upgrade with `--reset-then-reuse-values`, or with your values file (`-f`):

```bash
helm upgrade kubetower <chart> --version 0.7.0 --reset-then-reuse-values
```

To turn debug containers on, add `--set rbac.debug=true` (with `rbac.exec`).

## To 0.4.0: no Secret read by default, and no password in the log

**`rbac.readSecrets` is now `false` by default.** The role no longer grants
`get` and `list` on `secrets` cluster-wide unless you ask for it, so the
Config > Secrets page and the Helm release list report a denial, and so do the
extra pages that read a Secret (the table under [Extra pages](extras.md#extra-pages-extras)).
To keep the previous behaviour:

```bash
helm upgrade kubetower <chart> --reset-then-reuse-values --set rbac.readSecrets=true
```

It gives every Secret in the cluster, this release's session key included, to
whoever signs in.

**The chart draws the shared password itself** when the password route is
offered and neither `auth.passwordHash` nor `auth.existingSecret` is set. The
pod gets only its hash (`KT_PASSWORD_HASH`), the password is in the Secret
`<release>-kubetower-initial-password`, and the console no longer prints a
password in its log. Two consequences on upgrade:

- **A password the console drew under 0.3.0 stops working.** It lived in the
  state directory, and the hash in the environment now wins over it. Read the
  new one from that Secret, or keep the old one by setting `auth.passwordHash`
  to the `password_hash` in `credentials.json` in the state volume before
  upgrading.
- **`persistence.enabled=false` with no password configured is no longer
  refused**: the password no longer lives on that disk.

Under a tool that renders without a cluster (`helm template`, Argo CD), the
chart cannot read the drawn password back, so every render draws a new one:
set `auth.passwordHash` there, as for `auth.sessionSecret`.

## To 0.3.0: the role grants only what the console asks for

The `ClusterRole` is rendered from `charts/kubetower/console-needs.yaml` (see
[RBAC](rbac.md)), and an upgrade removes every grant the console never uses:
`watch`; `update`; the `*/scale` and `*/status` subresources; `pods/attach`;
`nodes/stats` and `nodes/metrics`; `get` on `metrics.k8s.io`; `list` on
`pods/log`; and every read of
`controllerrevisions`, `podtemplates`, `volumeattachments`, `csidrivers`,
`csinodes`, `csistoragecapacities` and `events.k8s.io` events.

The console itself loses nothing. **Under `serverProfile=false`, the shell in
the pod runs with this role too**, and these stop working there:

- `kubectl get -w`, `kubectl rollout status`, `kubectl wait`, and anything
  built on a watch or an informer;
- `kubectl replace`, `kubectl apply --force`, and anything else that sends an
  update;
- `kubectl scale` (the `scale` subresource);
- `kubectl attach`;
- `kubectl rollout history` and `kubectl rollout undo` on StatefulSets and
  DaemonSets (`controllerrevisions`);
- `kubectl top pod NAME` and `kubectl top node NAME` (`get` on
  `metrics.k8s.io`); the unnamed forms list, and still work.

If that shell needs them, bind a role of your own to the release's
ServiceAccount. The chart will not grant what the console does not ask for.
