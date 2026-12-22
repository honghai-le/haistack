#!/usr/bin/env bash
# Install haistack on a Linux or macOS machine: a CI shell runner or a developer workstation.
# Run it as root from a checkout of a tagged haistack release.
#
#   sudo harness/install/install-haistack.sh --wheel dist/haistack_guard-0.1.0-py3-none-any.whl [--claude]
#   sudo harness/install/install-haistack.sh --index-url https://pypi.registry.example.com/simple [--claude]
#
#   --wheel FILE      install the guard from a wheel you built in CI (no network needed)
#   --index-url URL   build and install the guard through your internal package mirror
#   --claude          also install the Claude Code managed settings and MCP configuration
#   --bedrock         with --claude: Claude Code uses Amazon Bedrock (the AWS add-on)
#   --prefix DIR      default /opt/haistack
#   --etc DIR         default /etc/haistack
#   --python BIN      default python3 (3.9 or later)
#
# Everything installed belongs to root and is read-only for other users, so a CI job
# or an agent running as a normal user cannot change the guard, its policy or the
# scripts the CI components run.
set -euo pipefail

prefix=/opt/haistack etc=/etc/haistack python=python3 wheel="" index_url="" claude=0 bedrock=0
usage() { sed -n '2,18p' "$0" | sed 's/^# \{0,1\}//'; exit 2; }
while [ $# -gt 0 ]; do
  case "$1" in
    --wheel) wheel="$2"; shift 2 ;;
    --index-url) index_url="$2"; shift 2 ;;
    --claude) claude=1; shift ;;
    --bedrock) bedrock=1; shift ;;
    --prefix) prefix="$2"; shift 2 ;;
    --etc) etc="$2"; shift 2 ;;
    --python) python="$2"; shift 2 ;;
    -h|--help) usage ;;
    *) echo "unknown option: $1" >&2; usage ;;
  esac
done
[ "$(id -u)" = 0 ] || { echo "run as root" >&2; exit 2; }
[ -n "$wheel" ] || [ -n "$index_url" ] || { echo "give --wheel or --index-url" >&2; usage; }
[ "$bedrock" = 0 ] || [ "$claude" = 1 ] || { echo "--bedrock needs --claude" >&2; usage; }
"$python" -c 'import sys; sys.exit(sys.version_info < (3, 9))' || { echo "$python must be Python 3.9 or later" >&2; exit 2; }

src="$(cd "$(dirname "$0")/../.." && pwd)"
[ -f "$src/rulebook/rules.json" ] && [ -f "$src/harness/policy/guard-policy.json" ] \
  || { echo "run this from a haistack checkout" >&2; exit 2; }

umask 022
echo "== guard in $prefix/venv"
install -d -o root -m 0755 "$prefix"
"$python" -m venv --clear "$prefix/venv"
if [ -n "$wheel" ]; then
  "$prefix/venv/bin/pip" install --quiet --no-index "$wheel"
else
  "$prefix/venv/bin/pip" install --quiet --index-url "$index_url" "$src/guard"
fi
"$prefix/venv/bin/haistack-guard" --help >/dev/null
# The guard and the Claude Code settings know the sandbox by its plain name.
install -d -m 0755 /usr/local/bin
ln -sfn "$prefix/venv/bin/haistack-sandbox" /usr/local/bin/haistack-sandbox

echo "== rulebook and CI scripts in $prefix/share"
rm -rf "$prefix/share.new"
install -d -m 0755 "$prefix/share.new"
cp -R "$src/rulebook" "$src/harness" "$prefix/share.new/"
find "$prefix/share.new" -name '__pycache__' -prune -exec rm -rf {} +
rm -rf "$prefix/share"
mv "$prefix/share.new" "$prefix/share"

echo "== policy in $etc"
install -d -m 0755 "$etc"
install -m 0644 "$src/harness/policy/guard-policy.json" "$etc/guard-policy.json"
if [ ! -f "$etc/mcp-pins.json" ]; then
  echo "  no $etc/mcp-pins.json yet: the MCP proxy hides every tool until an admin pins them"
  echo "  (haistack-guard mcp-pin, see harness/claude/README.md)"
fi

if [ "$claude" = 1 ]; then
  case "$(uname -s)" in
    Linux) cdir=/etc/claude-code ;;
    Darwin) cdir="/Library/Application Support/ClaudeCode" ;;
    *) echo "unsupported OS for --claude" >&2; exit 2 ;;
  esac
  echo "== Claude Code managed files in $cdir"
  install -d -m 0755 "$cdir" "$cdir/managed-settings.d"
  files="managed-settings.json managed-mcp.json"
  if [ "$bedrock" = 1 ]; then files="$files managed-settings.d/20-bedrock.json"; else rm -f "$cdir/managed-settings.d/20-bedrock.json"; fi
  for f in $files; do
    sed -e "s#/opt/haistack#$prefix#g" -e "s#/etc/haistack#$etc#g" "$src/harness/claude/$f" > "$cdir/$f.new"
    "$python" -m json.tool "$cdir/$f.new" >/dev/null
    chmod 0644 "$cdir/$f.new"
    mv "$cdir/$f.new" "$cdir/$f"
  done
  echo "  replace every <...> and example.com value in $cdir before users start Claude Code:"
  grep -rnoE '<[^>"]+>|[a-z.]+\.example\.com' "$cdir" | sort -u | sed 's/^/    /' || true
fi

chown -R root "$prefix" "$etc"
chmod -R go-w "$prefix" "$etc"

echo "== check"
bad="$(find "$prefix" "$etc" -perm -o+w -print -quit)"
[ -z "$bad" ] || { echo "world-writable file: $bad" >&2; exit 1; }
echo '{"tool_name":"Bash","tool_input":{"command":"cat .env"},"cwd":"/"}' \
  | "$prefix/venv/bin/haistack-guard" hook claude pre --policy "$etc/guard-policy.json" --home "$(mktemp -d)" \
  | grep -q '"deny"' || { echo "the guard did not block a test call" >&2; exit 1; }
echo "haistack installed. The guard blocks a test call to read .env."
