#!/bin/sh
# Container start: load the sample policies into an empty database, then run the given command.
set -e

if [ "${SEED_SAMPLE_DATA:-true}" = "true" ]; then
    # Only when no documents are indexed yet, so documents and policy values that an admin
    # changed later are never overwritten on restart.
    if python - <<'EOF'
import sys
import db

with db.get_conn() as conn:   # also creates the tables on first start
    n = conn.execute("SELECT count(*) AS n FROM documents").fetchone()["n"]
sys.exit(0 if n == 0 else 1)
EOF
    then
        echo "Empty database: loading the sample policy documents and policy values"
        python ingest.py files sample_docs/it_policy.md sample_docs/hr_policy.md sample_docs/employee_handbook.pdf
        python ingest.py policy-values sample_docs/policy_values.csv
    else
        echo "Documents already indexed: skipping sample data"
    fi
fi

exec "$@"
