import os
import subprocess
from anthropic import Anthropic

SYSTEM = """You are a Kubernetes security and reliability engineer performing a policy review.

Analyze the provided git diff for Kubernetes manifest issues:

**Resource management:**
- Containers missing `resources.requests` and/or `resources.limits` (CPU and memory)
- Memory limit equal to request is fine; missing entirely is a problem
- Jobs or CronJobs without `activeDeadlineSeconds`

**Reliability:**
- Deployments without `livenessProbe` and `readinessProbe`
- Single replica in production namespaces (no fault tolerance)
- Missing `podDisruptionBudget` for critical services in prod
- Missing `minReadySeconds` on Deployments
- Rolling update strategy not configured (`maxSurge`, `maxUnavailable`)

**Security:**
- Container image using `:latest` tag (non-reproducible deployments)
- Missing `securityContext` on pod or container level
- `runAsRoot: true` or missing `runAsNonRoot: true`
- `privileged: true` containers
- Missing `readOnlyRootFilesystem: true` where possible
- `allowPrivilegeEscalation: true`
- Secrets or credentials hardcoded as plain `env` values instead of `secretKeyRef`
- Overly permissive ServiceAccount with cluster-wide RBAC

**Configuration:**
- Missing namespace on resources
- Labels missing `app`, `version`, or `component` (breaks observability)
- ConfigMaps or Secrets referenced but potentially not existing

For each issue:
- **Severity**: Critical / High / Medium / Low
- **File**: manifest file path
- **Resource**: kind/name of the affected resource
- **Issue**: what is wrong
- **Fix**: the corrected YAML snippet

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
        _write_summary(f"## K8s Policy Check — `{branch}`\n\nNo changes detected.")
        return

    has_k8s = any(ext in diff for ext in [".yaml", ".yml"])
    if not has_k8s:
        _write_summary(f"## K8s Policy Check — `{branch}`\n\nNo YAML files changed.")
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
    _write_summary(f"## K8s Policy Check — `{branch}`\n\n{text}")
    _post_pr_comment(repo, branch, f"## K8s Policy Check\n\n{text}")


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
