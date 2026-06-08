import os
import subprocess
from anthropic import Anthropic

SYSTEM = """You are a senior .NET performance engineer performing a focused performance code review.

Analyze the provided C# git diff for performance and async anti-patterns specific to .NET and ASP.NET Core:

**Async/await anti-patterns:**
- Sync-over-async: `.Result`, `.Wait()`, `.GetAwaiter().GetResult()` — causes deadlocks in ASP.NET
- `async void` methods (only acceptable for event handlers)
- Missing `CancellationToken` parameters in async methods that do I/O
- `Task.Run` wrapping synchronous work inside ASP.NET controllers
- Unnecessary `await` on a single `return` (should just return the Task)
- `.ConfigureAwait(false)` missing in library-level code
- Fire-and-forget tasks with no error handling

**Database and I/O:**
- N+1 query patterns: looping over a collection and querying the DB per item
- Missing `.AsNoTracking()` on read-only EF Core queries
- Fetching entire entities when only a few columns are needed (missing `.Select()`)
- Synchronous EF Core calls (`.ToList()` instead of `.ToListAsync()`)
- Missing pagination on queries that could return large result sets

**Memory and allocations:**
- String concatenation in loops (use StringBuilder or interpolation once)
- LINQ `.ToList()` where `.Any()` or `.FirstOrDefault()` is sufficient
- Unnecessary `ToList()` before `foreach`
- Boxing value types unnecessarily
- Large object allocations in hot paths

**General:**
- Missing response caching on read endpoints
- Synchronous file I/O where async exists

For each issue:
- **Severity**: Critical / High / Medium / Low
- **Location**: file and line
- **Pattern**: name of the anti-pattern
- **Description**: why it's a problem
- **Fix**: corrected code snippet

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
        _write_summary(f"## Performance Review — `{branch}`\n\nNo changes detected.")
        return

    cs_changes = [l for l in diff.splitlines() if l.startswith(("+++", "---", "+", "-")) and ".cs" in l or not l.startswith(("+++", "---", "+", "-"))]
    if not any(".cs" in l for l in diff.splitlines()[:50]):
        _write_summary(f"## Performance Review — `{branch}`\n\nNo C# files changed.")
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
    _write_summary(f"## Performance Review — `{branch}`\n\n{text}")
    _post_pr_comment(repo, branch, f"## Performance Review\n\n{text}")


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
