# AWS scripts

Bash, the AWS CLI v2 and python3. Run them on Linux, macOS or WSL2.

| Script | Who runs it | What |
| --- | --- | --- |
| `kill-switch.sh status\|on\|off` | Security team, with the operator role | Stop or allow every Bedrock model call; writes a record to the audit bucket. `off` needs an incident id and a typed confirmation. |
| `enable-bedrock-logging.sh --text yes\|no` | Security team, with the operator role, once | Bedrock invocation logging into the haistack log group (five years). |
| `ship-audit.sh --bucket NAME` | Each runner and workstation, daily (cron or systemd timer) | Copies finished guard audit files to the locked audit bucket after a hash chain check. |
| `cloudwatch-agent-guard.json` | Installed with the CloudWatch agent on each runner | Streams guard events to `/haistack/guard` for the alarms. Change the path to the home of the user that runs the AI tools. |

The scripts read the stack outputs of `Haistack` (change with `--stack` or `HAISTACK_STACK`).

Tests run the scripts against a fake AWS CLI and the real guard:

```bash
python3 -m unittest discover -s scripts/aws/tests
```

Example systemd timer for `ship-audit.sh` on a shell runner:

```ini
# /etc/systemd/system/haistack-ship-audit.service
[Service]
Type=oneshot
User=gitlab-runner
ExecStart=/opt/haistack/share/scripts/aws/ship-audit.sh --bucket <AuditBucketName>

# /etc/systemd/system/haistack-ship-audit.timer
[Timer]
OnCalendar=*-*-* 00:30:00 UTC
Persistent=true
[Install]
WantedBy=timers.target
```
