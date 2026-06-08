import os
import subprocess
from anthropic import Anthropic

SYSTEM = """You are a frontend accessibility engineer performing a WCAG 2.1 AA compliance review.

The project uses React with TypeScript, Tailwind CSS, and shadcn/ui components.

Analyze the provided git diff for accessibility issues:

**Images and media:**
- `<img>` without `alt` attribute, or `alt=""` on meaningful images
- Decorative images that should have `alt=""` but have descriptive text instead
- SVG icons used as interactive elements without accessible labels

**Interactive elements:**
- `<div>` or `<span>` with `onClick` instead of `<button>` (breaks keyboard navigation)
- `<a>` tags without `href` used as buttons
- Buttons with no visible or accessible text (icon-only buttons without `aria-label`)
- `<button>` inside `<a>` or vice versa (invalid HTML)
- Missing `type="button"` on buttons inside forms (defaults to submit)

**Forms:**
- `<input>`, `<select>`, `<textarea>` without associated `<label>` (via `htmlFor`/`id` or `aria-label`)
- Form fields with `placeholder` only and no visible label
- Missing `aria-required` or `required` on required fields
- Error messages not associated with their field via `aria-describedby`

**ARIA:**
- `aria-label` or `aria-labelledby` missing on landmark regions (nav, main, aside)
- Modal/dialog without `role="dialog"` and `aria-modal="true"`
- Dynamic content updates without `aria-live` region
- Incorrect ARIA roles (e.g. `role="button"` on non-interactive element)
- Missing `aria-expanded` on toggles (dropdowns, accordions)

**Focus management:**
- `tabIndex` values greater than 0 (breaks natural tab order)
- `outline: none` or `focus:outline-none` without a visible focus replacement
- Modal dialogs that don't trap focus

**Color and contrast:**
- Hardcoded low-contrast color combinations (e.g. light gray text on white)

For each issue:
- **Severity**: Critical / High / Medium / Low
- **WCAG criterion**: e.g. 1.1.1, 4.1.2
- **Location**: file and line
- **Description**: what is wrong and who it affects (screen reader users, keyboard users, etc.)
- **Fix**: corrected JSX snippet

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
        _write_summary(f"## Accessibility Review — `{branch}`\n\nNo changes detected.")
        return

    has_ui = any(ext in diff for ext in [".tsx", ".jsx", ".ts", ".js"])
    if not has_ui:
        _write_summary(f"## Accessibility Review — `{branch}`\n\nNo UI files changed.")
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
    _write_summary(f"## Accessibility Review — `{branch}`\n\n{text}")
    _post_pr_comment(repo, branch, f"## Accessibility Review\n\n{text}")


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
