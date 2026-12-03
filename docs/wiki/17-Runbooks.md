![wiki-banner.svg](images/wiki-banner.svg)
![accent-divider](images/accent-divider.svg)
# Runbooks

This page provides step-by-step operational procedures for common tasks.

![accent-divider](images/accent-divider.svg)
## Diagnose before recovery

For a failed or unhealthy pod, first inspect its events, current/previous logs, owning Deployment/StatefulSet, ArgoCD reconciliation and related PVCs. Check node conditions and Ceph health when symptoms involve storage or scheduling. Record the observed cause and the smallest recovery action that addresses it.

Review that concrete action and its data impact with the operator before changing the live cluster. Namespace deletion, application reset, PVC removal and cold-start cleanup are explicit recovery procedures; a bad pod state alone does not authorize them. For Nextcloud migration failures, follow the [migration recovery boundaries](26-Nextcloud-PostgreSQL-Migration#failure-boundaries-and-recovery) and preserve the current database, writer barrier and private evidence.


## Relocate the five HaGeZi NRD subscriptions

Use this procedure only after the URL-only Core PR is reviewed and merged and
an operator authorizes the live migration. It preserves the five non-overlapping
bands (`nrd7.txt`, `nrd14-8.txt`, `nrd21-15.txt`, `nrd28-22.txt`, `nrd35-29.txt`),
Adblock format, enabled states, IDs, comments, creation dates and groups. It adds
no feeds and changes no DGA selections or resources. Keep Pi-hole's existing
startup memory allowance (see OCE-857).

The old prefix is `https://raw.githubusercontent.com/hagezi/dns-blocklists/main/adblock/`;
the replacement is `https://raw.githubusercontent.com/hagezi/nrd/main/adblock/`.
[HaGeZi's README](https://github.com/hagezi/nrd#readme) defines the bands.
[Pi-hole supports domain-only ABP rules](https://docs.pi-hole.net/database/domain-database/#abp-style-entries).
Check every replacement with a complete successful download containing `||domain^`
entries before proceeding; a nonempty error page is not a feed.

### Why an in-place database update

Check `pihole version` before using this procedure. For FTL v6.5, the
[versioned list API schema](https://github.com/pi-hole/FTL/blob/v6.5/src/api/docs/content/specs/lists.yaml)
and [implementation](https://github.com/pi-hole/FTL/blob/v6.5/src/api/list.c)
identify the address by URI and offer no replacement-address field on PUT.
Deleting and recreating a subscription would lose its ID. Therefore the narrowly
scoped `useful_scripts/pihole/nrd-urls.sql` updates addresses in a single SQLite
transaction using Pi-hole's bundled SQLite interface. Reinvestigate the supported
API before using this with another version. The native `date_modified` trigger
runs; gravity statistics change during the later refresh.

### Capture and migrate

Run from an operator workstation with the reviewed Core checkout and kubectl.
Replace all uppercase placeholders. Keep raw output and backups in private,
gitignored evidence storage (directory 0700, files 0600), never in the public wiki.
Before mutation, review the offline backup recovery below with the operator,
including its brief DNS outage and ArgoCD pause. Do not proceed without that
recovery authorization. Pause other list editors and scheduled gravity updates for the maintenance window;
do not overlap a database rebuild with this transaction. Observe existing scheduling
before choosing the window; do not change the deployment's cron configuration.

```bash
umask 077
CORE=/ABSOLUTE/CORE
EVIDENCE=/ABSOLUTE/PRIVATE/EVIDENCE
mkdir -p "$EVIDENCE"
chmod 700 "$EVIDENCE"
kubectl -n pihole get pods
POD=SELECTED_READY_POD
kubectl -n pihole exec "$POD" -c pihole -- pihole version
kubectl -n pihole exec "$POD" -c pihole -- pihole-FTL sqlite3 -json /etc/pihole/gravity.db \
  'SELECT * FROM adlist ORDER BY id; SELECT * FROM adlist_by_group ORDER BY adlist_id,group_id;' \
  > "$EVIDENCE/lists-before.json"
kubectl -n pihole get pod "$POD" -o json > "$EVIDENCE/pod-before.json"
```

Review all rows and memberships, not just the five selected rows. Each band must
exist once at either prefix as a block subscription; any old/new collision,
including an allow-type row, stops the SQL without changes. A partially completed
migration can be resumed; rerunning the forward command does not rewrite already
migrated rows. The same guards apply in reverse. Do not bypass a failed guard.

Before mutation, take a consistent SQLite backup. Choose a unique absolute path
on the PVC, keep it private and confirm the backup command and integrity check
succeed. Retain it until DNS and reconciliation checks pass.

```bash
BACKUP=/etc/pihole/UNIQUE_PRIVATE_BACKUP.db
kubectl -n pihole exec "$POD" -c pihole -- sh -c 'umask 077; pihole-FTL sqlite3 /etc/pihole/gravity.db ".backup $1"' sh "$BACKUP"
kubectl -n pihole exec "$POD" -c pihole -- pihole-FTL sqlite3 "$BACKUP" 'PRAGMA integrity_check;'
kubectl -n pihole exec -i "$POD" -c pihole -- pihole-FTL sqlite3 -bail \
  -cmd '.parameter set :rollback 0' /etc/pihole/gravity.db \
  < "$CORE/useful_scripts/pihole/nrd-urls.sql"
kubectl -n pihole exec "$POD" -c pihole -- pihole-FTL sqlite3 -json /etc/pihole/gravity.db \
  'SELECT * FROM adlist ORDER BY id; SELECT * FROM adlist_by_group ORDER BY adlist_id,group_id;' \
  > "$EVIDENCE/lists-after.json"
```

Compare before/after: exactly the selected addresses and their modification times
may differ; every ID, enabled state, type, comment, creation date, group membership
and unrelated row must match. Stop on any unexpected difference. The SQL does
not insert or delete rows. `-bail` is mandatory: on a guard failure the connection
closes and rolls back the entire transaction.

### Refresh, verify and reconcile

```bash
kubectl -n pihole exec "$POD" -c pihole -- pihole -g > "$EVIDENCE/gravity.log" 2>&1
kubectl -n pihole exec "$POD" -c pihole -- pihole-FTL sqlite3 -json /etc/pihole/gravity.db \
  "SELECT id,address,enabled,type,status,number,invalid_domains,abp_entries,date_updated FROM adlist ORDER BY id;
   SELECT adlist_id,count(*) AS usable_entries FROM gravity GROUP BY adlist_id;
   SELECT * FROM adlist_by_group ORDER BY adlist_id,group_id;" \
  > "$EVIDENCE/gravity-after.json"
dig @PIHOLE_DNS_IP example.com A
dig @PIHOLE_DNS_IP example.com A +tcp
dig @PIHOLE_DNS_IP KNOWN_INTERNAL_HOST A
dig @PIHOLE_DNS_IP SELECTED_BLOCKED_DOMAIN A
kubectl -n pihole get pods -o json > "$EVIDENCE/pods-health-first.json"
```

Require gravity exit 0 and inspect the log for a successful download and parsed
entries for **each** of the five enabled feeds; cached entries alone do not prove
a download succeeded. Match the five preserved IDs to positive per-feed gravity
counts and updated statistics, with no affected enabled subscription at the old
prefix. Select the blocking query from a newly downloaded feed, confirm it with
`pihole query SELECTED_BLOCKED_DOMAIN`, and verify the DNS response matches the
configured blocking mode for a client in the affected group. Ordinary public and
internal resolution must still work. Save query output privately.

Hard-refresh the `pihole` ArgoCD application and perform normal reconciliation
through ArgoCD after merge. Its source is chart 2.35.0 with a remote Core `master`
values URL (see [deployment ownership](27-Deployment-and-Validation)); the chart
revision is not a Git commit receipt. Verify the rendered adlists ConfigMap uses
the five merged URLs and compare it with the reviewed Git values. Require
Synced/Healthy, then repeat the database/membership and DNS checks above.
The values seed only a fresh gravity.db, so reconciliation alone cannot migrate
existing rows. After any rollout, reselect the Ready pod and capture readiness
and both container restart counts twice, at least five minutes apart; require
all containers Ready and no increasing restart count. Keep raw receipts private.

If DNS is harmed, stop and reverse the address change with the same reviewed SQL:

```bash
kubectl -n pihole exec -i "$POD" -c pihole -- pihole-FTL sqlite3 -bail \
  -cmd '.parameter set :rollback 1' /etc/pihole/gravity.db \
  < "$CORE/useful_scripts/pihole/nrd-urls.sql"
```

Coordinate the Git PR revert through the VP and ArgoCD. Reversal restores
subscription addresses, not downloaded gravity content, and the old URLs may
still return 404. If the refresh damaged filtering, use the reviewed offline recovery below.
Recheck DNS, groups and health before claiming recovery. Preserve the backup
and failed refresh evidence.

### Offline backup recovery if gravity harms DNS

This recovery temporarily stops Pi-hole DNS. Authorize this concrete fallback
before migration, while DNS still works. Record the Deployment name, original
replica count, PVC claim mounted at `/etc/pihole`, exact running Pi-hole image
(including digest where available), and ArgoCD automated sync/prune/selfHeal
settings in private evidence. Prepare the following maintenance Pod manifest
locally, replacing the image and claim placeholders from that recorded
Deployment. It bypasses the image entrypoint, so it starts neither FTL nor cron.
Do not use a different PVC or an unreviewed image.

```yaml
apiVersion: v1
kind: Pod
metadata:
  name: pihole-restore
  namespace: pihole
spec:
  restartPolicy: Never
  containers:
    - name: restore
      image: PINNED_PIHOLE_IMAGE
      imagePullPolicy: IfNotPresent
      command: ["sleep", "3600"]
      volumeMounts:
        - name: data
          mountPath: /etc/pihole
  volumes:
    - name: data
      persistentVolumeClaim:
        claimName: EXISTING_PIHOLE_CLAIM
```

Once backup integrity is confirmed, pause ArgoCD automation and scale down the
recorded Deployment. Wait until **all** its pods have terminated and no gravity
process or other database writer remains. Then mount that same PVC in the
maintenance Pod. Stop if ArgoCD or another controller recreates a writer.

```bash
argocd app set pihole --sync-policy none
kubectl -n pihole scale deployment/SELECTED_DEPLOYMENT --replicas=0
kubectl -n pihole wait --for=delete pod/SELECTED_PIHOLE_POD --timeout=180s
kubectl -n pihole get pods
kubectl apply -f /ABSOLUTE/PRIVATE/pihole-restore.yaml
kubectl -n pihole wait --for=condition=Ready pod/pihole-restore --timeout=180s
kubectl -n pihole exec pihole-restore -c restore -- pihole-FTL sqlite3 "$BACKUP" 'PRAGMA integrity_check;'
kubectl -n pihole exec pihole-restore -c restore -- pihole-FTL sqlite3 -bail \
  /etc/pihole/gravity.db ".restore $BACKUP"
kubectl -n pihole exec pihole-restore -c restore -- pihole-FTL sqlite3 \
  /etc/pihole/gravity.db 'PRAGMA integrity_check;'
kubectl -n pihole delete pod/pihole-restore --wait=true
kubectl -n pihole scale deployment/SELECTED_DEPLOYMENT --replicas=ORIGINAL_REPLICAS
```

Require `ok` from each integrity check and successful command exits; stop on a
failure rather than starting FTL against an unverified database. The SQLite
restore API restores the complete pre-change database, including gravity content
and metadata, while it is offline; do not copy over an open database or remove
WAL files manually. On restart, verify public/internal DNS and known pre-change
blocking, all rows/groups against the backup, and stable readiness/restarts twice
at least five minutes apart. Do not refresh the discontinued feeds during recovery.
The VP reverts the Git PR and hard-refreshes ArgoCD, confirms the reverted
rendered values, and restores the **recorded** automation settings (for the
existing automated/prune/selfHeal configuration: `argocd app set pihole
--sync-policy automated --auto-prune --self-heal`). Repeat DNS and row/group
checks after reconciliation. Only claim recovery once those observations pass.


## Cold Start Cycle
1) Stage 1 — Wipe (destructive):
- Set in `ansible/config.yml`: `cold_start_stage_1_wipe_cluster: true` and optionally `perform_physical_disk_wipe: true`.
- Run: `ansible-playbook cleanup.yml`.

2) Stage 2 — Install Infrastructure:
- Set: `cold_start_stage_2_install_infrastructure: true`.
- Run: `ansible-playbook main.yml`.

3) Stage 3 — Deploy Applications:
- Set: `cold_start_stage_3_install_applications: true` and enable per-app `manual_install_*` flags.
- Run: `ansible-playbook main.yml`.

![accent-divider](images/accent-divider.svg)
## Reset an Application (keep or delete data)

Use only after diagnosis and explicit approval of the selected application and PVC/data handling. Review every enabled cleanup switch before invoking the cleanup playbook.

1) In `ansible/config.yml` set `run_pod_cleanup: true`.
2) In `pod_cleanup_list`, keep only the target app and choose `delete_pvc: true|false`.
3) Run: `ansible-playbook cleanup.yml`.
4) Redeploy via Stage 3 if desired.

![accent-divider](images/accent-divider.svg)
## Rotate Internal CA
1) Create a new Intermediate CA signed by the offline Root CA.
2) Update cert-manager `ClusterIssuer` to reference the new Intermediate.
3) Trigger re-issuance of app certificates.
4) Distribute (or ensure trust of) the Root CA on client devices.

![accent-divider](images/accent-divider.svg)
## Add/Replace a Node
1) Image OS, set static DHCP reservation, ensure SSH.
2) Join as worker with k3s token; verify with `kubectl get nodes`.
3) Label/taint as needed and confirm workloads schedule as expected.

![accent-divider](images/accent-divider.svg)
## Upgrade k3s
1) Drain control plane node; upgrade; uncordon.
2) Sequentially drain/upgrade worker nodes; uncordon each.
3) Verify node readiness and workload recovery.

![accent-divider](images/accent-divider.svg)
## Observability Quick-Checks
- Prefer accessing UIs via Ingress + TLS at Traefik VIP.
- Check node-exporter and kube-state-metrics.

![accent-divider](images/accent-divider.svg)
## Secrets & Credentials
- Do not commit real credentials. Use Ansible Vault for secrets and GitHub Actions secrets for CI.
- If secrets were previously committed, rotate immediately and remove from repo history if necessary.

![accent-divider](images/accent-divider.svg)
## Edit a Home Assistant Dashboard via Code
Don't hand-edit `/config/.storage/lovelace.dashboard_<name>` directly — HA
owns that file and can overwrite an edit made while it's live. Use
`deployments/home-assistant/ha_dashboard_edit.py` (alongside the HA
deployment manifests it operates on), which calls the same
`lovelace/config` / `lovelace/config/save` WebSocket API the frontend
itself uses:
1) Create a Long-Lived Access Token: HA profile (bottom-left) → Security → Long-Lived Access Tokens.
2) Find the dashboard's real `url_path` (not necessarily its title): `kubectl exec -n home-assistant home-assistant-0 -c home-assistant -- cat /config/.storage/lovelace_dashboards`.
3) Edit `NEW_CARDS` in the script for whatever card(s) you're adding.
4) `kubectl cp deployments/home-assistant/ha_dashboard_edit.py home-assistant/home-assistant-0:/tmp/ha_dashboard_edit.py -c home-assistant`
5) `kubectl exec -n home-assistant home-assistant-0 -c home-assistant -- env HA_TOKEN="<token>" HA_DASHBOARD_URL_PATH="<url_path>" python3 /tmp/ha_dashboard_edit.py`
6) Revoke the token from the same Security screen once done, if it was only needed for this edit.

![accent-divider](images/accent-divider.svg)