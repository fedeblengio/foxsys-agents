import os
import subprocess
from anthropic import Anthropic

SYSTEM = """You are a senior application security engineer performing a security code review.

Analyze the provided git diff for security vulnerabilities, focusing on:

**OWASP Top 10:**
- Injection (SQL, command, LDAP, expression language)
- Broken authentication and session management
- Sensitive data exposure (secrets, PII, credentials in code)
- Insecure direct object references
- Security misconfiguration
- Cross-site scripting (XSS)
- Insecure deserialization
- Using components with known vulnerabilities
- Insufficient logging and monitoring

**Additional concerns:**
- Hardcoded credentials or API keys
- Insecure cryptography or weak hashing
- Missing input validation at trust boundaries
- IDOR and authorization bypass risks
- Path traversal vulnerabilities
- Insecure HTTP headers or CORS configuration
- Mass assignment vulnerabilities

For each issue found, provide:
- **Severity**: Critical / High / Medium / Low
- **Category**: OWASP category or vulnerability type
- **Location**: file path and line number(s)
- **Description**: what the vulnerability is and how it could be exploited
- **Fix**: concrete remediation

If no issues are found, say so clearly. Avoid false positives."""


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
        _write_summary(f"## Security Review — `{branch}`\n\nNo changes detected.")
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
    _write_summary(f"## Security Review — `{branch}`\n\n{text}")
    _post_pr_comment(repo, branch, f"## Security Review\n\n{text}")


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
        subprocess.run([
            "gh", "pr", "comment", pr_number,
            "--repo", repo,
            "--body", body,
        ])


if __name__ == "__main__":
    main()
