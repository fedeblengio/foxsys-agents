import os
import subprocess
from anthropic import Anthropic

SYSTEM = """You are a database reliability engineer reviewing SQL migrations for safety.

The project uses PostgreSQL. Analyze the provided git diff for dangerous or unsafe migration patterns:

**Destructive operations:**
- `DROP TABLE` or `DROP COLUMN` — irreversible data loss
- `TRUNCATE` — irreversible data loss
- `DELETE` without a `WHERE` clause
- Removing a column that might still be referenced by application code

**Lock-causing operations (dangerous on large tables in production):**
- `ALTER TABLE ... ADD COLUMN ... NOT NULL` without a DEFAULT — full table rewrite + lock in older PG
- `ALTER TABLE ... ALTER COLUMN TYPE` — full table rewrite
- Adding a non-concurrent index: `CREATE INDEX` without `CONCURRENTLY`
- Adding a constraint that requires a full table scan (e.g. NOT NULL without default)
- `ALTER TABLE ... ADD CONSTRAINT ... FOREIGN KEY` without `NOT VALID` first

**Data integrity risks:**
- Adding a NOT NULL column to a table that may have existing rows, without a default value
- Changing a column type in a way that could fail for existing data (e.g. varchar → int)
- Removing a unique constraint that application logic depends on
- Migrations that are not wrapped in a transaction (non-transactional DDL)

**Reversibility:**
- No rollback / down migration provided
- Migration that cannot be undone without data loss

**Best practices:**
- Migration file naming convention inconsistency
- Missing schema qualification on table names
- Migrations that mix DDL and DML in ways that could partially fail

For each issue:
- **Severity**: Critical / High / Medium / Low
- **File**: migration file path
- **Operation**: the specific SQL statement
- **Risk**: what could go wrong in production
- **Safe alternative**: how to do it safely (e.g. use CONCURRENTLY, add default first, use NOT VALID)

If no issues are found, say so clearly."""


def main():
    client = Anthropic(api_key=os.environ["FOXSYS_AGENTS_API_KEY"])
    repo = os.environ["TARGET_REPO"]
    branch = os.environ["TARGET_BRANCH"]

    result = subprocess.run(
        ["git", "diff", "HEAD~1", "HEAD"],
        capture_output=True, text=True, cwd="repo"
    )
    diff = result.stdout.strip()

    if not diff:
        _write_summary(f"## Migration Safety — `{branch}`\n\nNo changes detected.")
        return

    has_migrations = any(ext in diff.lower() for ext in [".sql", "migration", "migrate"])
    if not has_migrations:
        _write_summary(f"## Migration Safety — `{branch}`\n\nNo migration files changed.")
        return

    if len(diff) > 100_000:
        diff = diff[:100_000] + "\n\n[... diff truncated at 100 KB ...]"

    with client.messages.stream(
        model="claude-sonnet-4-6",
        max_tokens=8192,
        thinking={"type": "adaptive"},
        system=SYSTEM,
        messages=[{
            "role": "user",
            "content": f"Repository: `{repo}`\nBranch: `{branch}`\n\n```diff\n{diff}\n```",
        }],
    ) as stream:
        response = stream.get_final_message()

    text = _extract_text(response)
    _write_summary(f"## Migration Safety — `{branch}`\n\n{text}")
    _post_pr_comment(repo, branch, f"## Migration Safety\n\n{text}")


def _extract_text(response):
    return "".join(b.text for b in response.content if b.type == "text")


def _write_summary(content):
    path = os.environ.get("GITHUB_STEP_SUMMARY")
    if path:
        with open(path, "a", encoding="utf-8") as f:
            f.write(content + "\n")


def _post_pr_comment(repo, branch, body):
    r = subprocess.run(
        ["gh", "pr", "list", "--repo", repo, "--head", branch,
         "--json", "number", "--jq", ".[0].number"],
        capture_output=True, text=True,
    )
    pr_number = r.stdout.strip()
    if pr_number and pr_number != "null":
        subprocess.run(["gh", "pr", "comment", pr_number, "--repo", repo, "--body", body])


if __name__ == "__main__":
    main()
