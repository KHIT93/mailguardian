#!/bin/sh
# A no-op sendmail for local end-to-end runs: accepts the message on
# stdin and exits 0, so the release/re-scan requeue succeeds where no
# Postfix exists. Development tooling only.
cat > /dev/null
exit 0
