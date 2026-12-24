# BibleTags staging recovery

Run `bash ops/aws/package.sh` from a clean Linux checkout with Node 24, npm 11 and Python 3. It creates candidate/bibletags.zip and SHA256SUMS. The ZIP contains both handlers. Packaging does not invoke either handler or connect to AWS. Do not commit the candidate directory. No Serverless CLI or subscription is needed.

In an authorized us-east-1 CloudShell session, run `python3 ops/aws/preflight.py ACCOUNT_NUMBER` with the expected account number. The check only reads staging metadata, the stack template in memory and the referenced deployment ZIP for comparison with the retained version hashes. Never paste templates, environment values, credentials or raw events into tickets. Run `python3 -m unittest discover -s ops/aws` for isolated checks.

A completed rollback with skipped functions does not restore them or their permissions. Confirm both original names and proposed replacement names are absent. Review all output before preparing a change set. Keep the cron rule disabled. Do not reuse static AWS key overrides or enable staging email delivery. No stack execution is included here.
