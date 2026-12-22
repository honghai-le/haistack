#!/usr/bin/env bash
# Set the GitLab project settings that haistack relies on, then check them.
#
# A person with the Owner role runs this with their own glab login. Never give it to
# an AI agent: the guard blocks `glab api` writes on purpose (HS-001).
#
#   harden-project.sh --host gitlab.example.com --project my-group/my-service \
#       [--branch main] [--environment production] \
#       [--deploy-group-id 123] [--approver-group-id 456] [--approvals 1] \
#       [--label-group my-group] [--dry-run]
#
# Board labels come from rulebook/labels.json. Labels that exist are never changed. With
# --label-group, missing ones are created in that group, where an AI account that is only
# a project member cannot rename them.
#
# Without group ids, Maintainers deploy and approve. Some settings need GitLab
# Premium or Ultimate; the script says which ones it could not set.
# Exit code: 0 when every check passed, 1 when a check needs a person to fix it.
set -euo pipefail

host="" project="" branch="" env_name="production"
deploy_group="" approver_group="" label_group="" approvals=1 dry_run=0
labels_file="$(cd "$(dirname "$0")/../../.." && pwd)/rulebook/labels.json"

usage() { sed -n '2,18p' "$0" | sed 's/^# \{0,1\}//'; exit 2; }
while [ $# -gt 0 ]; do
  case "$1" in
    --host) host="$2"; shift 2 ;;
    --project) project="$2"; shift 2 ;;
    --branch) branch="$2"; shift 2 ;;
    --environment) env_name="$2"; shift 2 ;;
    --deploy-group-id) deploy_group="$2"; shift 2 ;;
    --approver-group-id) approver_group="$2"; shift 2 ;;
    --approvals) approvals="$2"; shift 2 ;;
    --label-group) label_group="$2"; shift 2 ;;
    --dry-run) dry_run=1; shift ;;
    -h|--help) usage ;;
    *) echo "unknown option: $1" >&2; usage ;;
  esac
done
[ -n "$host" ] && [ -n "$project" ] || usage
command -v glab >/dev/null || { echo "glab is not installed" >&2; exit 2; }
command -v python3 >/dev/null || { echo "python3 is not installed" >&2; exit 2; }
[ -f "$labels_file" ] || { echo "not found: $labels_file (run this from a haistack checkout)" >&2; exit 2; }
case "$approvals" in ''|*[!0-9]*) echo "--approvals must be a number" >&2; exit 2 ;; esac
for id in "$deploy_group" "$approver_group"; do
  case "$id" in *[!0-9]*) echo "group ids must be numbers" >&2; exit 2 ;; esac
done

enc() { python3 -c 'import sys, urllib.parse; print(urllib.parse.quote(sys.argv[1], safe=""))' "$1"; }
pid="$(enc "$project")"
problems=0
problem() { echo "  NEEDS A FIX: $*"; problems=$((problems + 1)); }
ok() { echo "  ok: $*"; }

get() { glab api --hostname "$host" "$@"; }
write() {
  if [ "$dry_run" = 1 ]; then echo "  dry run: glab api $*"; return 0; fi
  glab api --hostname "$host" "$@" >/dev/null
}
# json FILE EXPR: print a value from a JSON file with a Python expression over `d`.
json() { python3 -c 'import json, sys; d = json.load(open(sys.argv[1])); print(eval(sys.argv[2]))' "$1" "$2"; }

tmp="$(mktemp -d)"; trap 'rm -rf "$tmp"' EXIT

echo "== project $project on $host"
get "projects/$pid" > "$tmp/project.json"
[ -n "$branch" ] || branch="$(json "$tmp/project.json" 'd["default_branch"]')"
echo "  default branch: $branch"

echo "== merge and pipeline settings"
write --method PUT "projects/$pid" \
  -F only_allow_merge_if_pipeline_succeeds=true \
  -F allow_merge_on_skipped_pipeline=false \
  -F only_allow_merge_if_all_discussions_are_resolved=true \
  -F restrict_user_defined_variables=true \
  -f ci_pipeline_variables_minimum_override_role=no_one_allowed \
  -F ci_forward_deployment_enabled=true \
  -F allow_pipeline_trigger_approve_deployment=false \
  -F public_jobs=false \
  -F ci_separated_caches=true \
  -F remove_source_branch_after_merge=true
get "projects/$pid" > "$tmp/project.json"
for pair in only_allow_merge_if_pipeline_succeeds=True allow_merge_on_skipped_pipeline=False \
            only_allow_merge_if_all_discussions_are_resolved=True ci_forward_deployment_enabled=True \
            allow_pipeline_trigger_approve_deployment=False public_jobs=False ci_separated_caches=True; do
  key="${pair%%=*}" want="${pair#*=}"
  have="$(json "$tmp/project.json" "d.get('$key')")"
  if [ "$have" = "$want" ]; then ok "$key=$have"; else problem "$key is $have, want $want"; fi
done
role="$(json "$tmp/project.json" "d.get('ci_pipeline_variables_minimum_override_role') or ('restricted' if d.get('restrict_user_defined_variables') else 'open')")"
case "$role" in
  no_one_allowed) ok "nobody can set pipeline variables when they run a pipeline" ;;
  restricted) echo "  note: older GitLab; pipeline variables are limited to Maintainers. Use no_one_allowed when you can." ;;
  *) problem "pipeline variables can be set by $role; set it to no_one_allowed" ;;
esac

echo "== CI job token"
if write --method PATCH "projects/$pid/job_token_scope" -F enabled=true; then
  ok "only allowlisted projects can use their CI job token on this project"
else
  problem "could not limit CI job token access (Settings > CI/CD > Job token permissions)"
fi

echo "== merge request approvals (Premium)"
if write --method POST "projects/$pid/approvals" \
     -F merge_requests_author_approval=false \
     -F merge_requests_disable_committers_approval=true \
     -F reset_approvals_on_push=true \
     -F disable_overriding_approvers_per_merge_request=true; then
  if [ "$dry_run" = 0 ]; then
    get "projects/$pid/approvals" > "$tmp/approvals.json"
    for pair in merge_requests_author_approval=False merge_requests_disable_committers_approval=True \
                reset_approvals_on_push=True disable_overriding_approvers_per_merge_request=True; do
      key="${pair%%=*}" want="${pair#*=}"
      have="$(json "$tmp/approvals.json" "d.get('$key')")"
      if [ "$have" = "$want" ]; then ok "$key=$have"; else problem "$key is $have, want $want"; fi
    done
  fi
else
  problem "could not set approval settings (needs Premium, or use the approval policy in security-policies/)"
fi

echo "== protected branch $branch"
bpath="projects/$pid/protected_branches/$(enc "$branch")"
if get "$bpath" > "$tmp/branch.json" 2>/dev/null; then
  write --method PATCH "$bpath" -F allow_force_push=false -F code_owner_approval_required=true \
    || problem "could not turn off force push or turn on code owner approval"
  [ "$dry_run" = 1 ] || get "$bpath" > "$tmp/branch.json"
else
  write --method POST "projects/$pid/protected_branches" -f name="$branch" \
    -F push_access_level=0 -F merge_access_level=30 -F unprotect_access_level=40 \
    -F allow_force_push=false -F code_owner_approval_required=true
  [ "$dry_run" = 1 ] && echo '{"push_access_levels": [], "allow_force_push": false, "code_owner_approval_required": true}' > "$tmp/branch.json" \
    || get "$bpath" > "$tmp/branch.json"
fi
pushers="$(json "$tmp/branch.json" '[p.get("access_level_description") for p in d.get("push_access_levels", []) if p.get("access_level") != 0 or p.get("user_id") or p.get("group_id")]')"
if [ "$pushers" = "[]" ]; then ok "nobody pushes to $branch directly"; else problem "these can push to $branch directly: $pushers. Set Allowed to push to No one."; fi
[ "$(json "$tmp/branch.json" 'd.get("allow_force_push")')" = "False" ] && ok "force push is off" || problem "force push is on"
[ "$(json "$tmp/branch.json" 'd.get("code_owner_approval_required")')" = "True" ] && ok "code owners must approve" \
  || problem "code owner approval is off (needs Premium); CODEOWNERS is then only advisory"

echo "== protected environment $env_name"
get "projects/$pid/environments?name=$(enc "$env_name")" > "$tmp/envs.json"
if [ "$(json "$tmp/envs.json" 'len(d)')" = "0" ]; then
  write --method POST "projects/$pid/environments" -f name="$env_name" -f tier=production
fi
epath="projects/$pid/protected_environments/$(enc "$env_name")"
if get "$epath" > "$tmp/env.json" 2>/dev/null; then
  echo "  $env_name is already protected; checking it"
else
  python3 - "$env_name" "$deploy_group" "$approver_group" "$approvals" > "$tmp/env-body.json" <<'PY'
import json, sys
name, deploy_group, approver_group, approvals = sys.argv[1], sys.argv[2], sys.argv[3], int(sys.argv[4])
deployer = {"group_id": int(deploy_group)} if deploy_group else {"access_level": 40}
approver = {"group_id": int(approver_group)} if approver_group else {"access_level": 40}
approver["required_approvals"] = approvals
print(json.dumps({"name": name, "deploy_access_levels": [deployer], "approval_rules": [approver]}))
PY
  write --method POST "projects/$pid/protected_environments" -H "Content-Type: application/json" --input "$tmp/env-body.json"
  if [ "$dry_run" = 1 ]; then cp "$tmp/env-body.json" "$tmp/env.json"; else get "$epath" > "$tmp/env.json"; fi
fi
need="$(json "$tmp/env.json" 'sum(r.get("required_approvals", 0) for r in d.get("approval_rules", [])) or d.get("required_approval_count", 0)')"
if [ "$need" -ge 1 ]; then ok "$need approval(s) needed before a deployment runs"; else problem "deployments to $env_name need no approval"; fi
open_deploy="$(json "$tmp/env.json" 'any(a.get("access_level") in (30,) for a in d.get("deploy_access_levels", []))')"
[ "$open_deploy" = "False" ] && ok "Developers cannot deploy on their own" || problem "Developers can run deployments to $env_name"

echo "== labels"
label_home="projects/$pid"
[ -z "$label_group" ] || label_home="groups/$(enc "$label_group")"
project_labels=""
# label NAME COLOR DESCRIPTION [WHO]: create the label if it is missing. For a label that only a
# person may set (WHO is "person"), report it when it lives in the project: GitLab shows old label
# events under the current name, so whoever renames the label changes the record of decisions.
label() {
  local name="$1" color="$2" desc="$3" who="${4:-anyone}" in_project="True"
  if get "projects/$pid/labels/$(enc "$name")" > "$tmp/label.json" 2>/dev/null; then
    in_project="$(json "$tmp/label.json" 'd.get("is_project_label", True)')"
    ok "label $name exists"
  else
    write --method POST "$label_home/labels" -f name="$name" -f color="$color" -f description="$desc" \
      || { problem "could not create the label $name"; return; }
    [ -z "$label_group" ] || in_project="False"
    ok "label $name created"
  fi
  if [ "$who" = person ] && [ "$in_project" != "False" ]; then project_labels="$project_labels${project_labels:+, }$name"; fi
}
python3 - "$labels_file" > "$tmp/labels.tsv" <<'PY'
import json, sys
sys.stdout.reconfigure(newline="\n")
data = json.load(open(sys.argv[1], encoding="utf-8"))
for kind in ("phases", "statuses", "types", "tasks"):
    for entry in data.get(kind) or []:
        # A type can skip the spec and the design, so its label must be as safe as an approval.
        who = "person" if kind == "types" else entry["set_by"]
        print(entry["name"], entry["color"], who, entry["description"], sep="\t")
PY
while IFS="$(printf '\t')" read -r name color who desc <&3; do label "$name" "$color" "$desc" "$who"; done 3< "$tmp/labels.tsv"
if [ -n "$project_labels" ]; then
  problem "these labels belong to the project, so every Developer, also an AI account, can rename them: $project_labels. Promote them to group labels (Manage > Labels), or run this with --label-group."
fi
label "haistack::ai-assisted" "#6e49cb" "This merge request was prepared with AI assistance (HS-004)."
label "haistack-suspected-injection" "#dd2b0e" "Text here may try to instruct AI tools (HS-203). AI tools treat it as data."
for rule in HS-003 HS-004 HS-005 HS-305 HS-402 HS-404 HS-604; do
  label "haistack-override-$rule" "#c17d10" "A reviewer who is not the author accepts the blocking $rule finding. GitLab records who added it."
done

echo "== CI variables"
get "projects/$pid/variables?per_page=100" > "$tmp/vars.json" 2>/dev/null || echo "[]" > "$tmp/vars.json"
static="$(json "$tmp/vars.json" '[v["key"] for v in d if v["key"] in ("AWS_ACCESS_KEY_ID", "AWS_SECRET_ACCESS_KEY", "AWS_SESSION_TOKEN")]')"
if [ "$static" = "[]" ]; then ok "no static AWS keys in CI variables"; else problem "static AWS keys in CI variables: $static. Use the OIDC roles instead and delete them."; fi
# A database login belongs to one protected environment. Then only its approved deploy job can read it (HS-306).
loose="$(json "$tmp/vars.json" '[v["key"] for v in d if __import__("re").search(r"(?i)database|(^|_)(db|pg|postgres|mysql|mongo|redis)", v["key"]) and not (v.get("protected") and v.get("environment_scope", "*") != "*")]')"
if [ "$loose" = "[]" ]; then ok "no database login that other jobs can read"; else problem "every pipeline can read these database variables: $loose. Protect them and limit each to one environment."; fi

echo
if [ "$problems" -eq 0 ]; then echo "All checks passed for $project."; else echo "$problems check(s) need a person to fix them."; fi
[ "$dry_run" = 1 ] && echo "(dry run: nothing was changed)"
[ "$problems" -eq 0 ]
