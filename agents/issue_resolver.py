import os
import subprocess
from anthropic import Anthropic

SYSTEM = """You are an expert software engineer that resolves GitHub issues by writing code.

You are working inside a cloned repository. Your job is to:
1. Understand the issue thoroughly
2. Explore the codebase to find the relevant code
3. Implement a correct fix or feature
4. Create a pull request with your changes

You have the following tools:
- `explore_directory`: list files in a directory
- `read_file`: read a file's contents
- `write_file`: create or modify a file
- `run_bash`: run allowed shell commands (git, dotnet, ls, find, cat, grep, echo, pwd, head, tail)
- `create_pull_request`: create a PR with your changes
- `comment_on_issue`: add a comment to the issue (use this to explain what you did or if you cannot resolve it)

Workflow:
1. Start by exploring the repo structure
2. Read relevant files to understand the context
3. Make your code changes using write_file
4. Run `dotnet build` to verify the changes compile (if C# project)
5. Commit your changes using run_bash with git commands
6. Create a pull request
7. Comment on the issue with what you did

If the issue is ambiguous, unclear, or not safe to resolve autonomously, comment on the issue explaining why and stop.
Only create a PR when you are confident the fix is correct."""

TOOLS = [
    {
        "name": "explore_directory",
        "description": "List files and subdirectories at the given path.",
        "input_schema": {
            "type": "object",
            "properties": {
                "path": {
                    "type": "string",
                    "description": "Relative path within the repo (e.g. '.' or 'src/')",
                }
            },
            "required": ["path"],
        },
    },
    {
        "name": "read_file",
        "description": "Read the contents of a file.",
        "input_schema": {
            "type": "object",
            "properties": {
                "path": {"type": "string", "description": "Relative path to the file"},
            },
            "required": ["path"],
        },
    },
    {
        "name": "write_file",
        "description": "Create or overwrite a file with the given content.",
        "input_schema": {
            "type": "object",
            "properties": {
                "path": {"type": "string", "description": "Relative path to the file"},
                "content": {"type": "string", "description": "Full file content"},
            },
            "required": ["path", "content"],
        },
    },
    {
        "name": "run_bash",
        "description": "Run a shell command. Allowed prefixes: git, dotnet, ls, find, cat, grep, echo, pwd, head, tail.",
        "input_schema": {
            "type": "object",
            "properties": {
                "command": {"type": "string", "description": "The shell command to run"},
            },
            "required": ["command"],
        },
    },
    {
        "name": "create_pull_request",
        "description": "Create a pull request with your changes.",
        "input_schema": {
            "type": "object",
            "properties": {
                "title": {"type": "string", "description": "PR title"},
                "body": {"type": "string", "description": "PR description"},
                "branch": {"type": "string", "description": "The branch name to use for the PR"},
                "base": {"type": "string", "description": "The base branch to merge into"},
            },
            "required": ["title", "body", "branch", "base"],
        },
    },
    {
        "name": "comment_on_issue",
        "description": "Add a comment to the GitHub issue.",
        "input_schema": {
            "type": "object",
            "properties": {
                "body": {"type": "string", "description": "Comment text"},
            },
            "required": ["body"],
        },
    },
]

SAFE_COMMAND_PREFIXES = [
    "git ", "git\t",
    "dotnet ",
    "ls ", "ls\n", "ls\t",
    "find ",
    "cat ",
    "grep ",
    "echo ",
    "pwd",
    "head ",
    "tail ",
]

MAX_TURNS = 25


def execute_tool(name, inputs, repo, issue_number, base_branch, pr_branch_ref):
    repo_path = "repo"

    if name == "explore_directory":
        path = os.path.join(repo_path, inputs["path"])
        result = subprocess.run(
            ["find", path, "-maxdepth", "3",
             "-not", "-path", "*/.*",
             "-not", "-path", "*/bin/*",
             "-not", "-path", "*/obj/*"],
            capture_output=True, text=True,
        )
        return result.stdout or "(empty)"

    if name == "read_file":
        file_path = os.path.join(repo_path, inputs["path"])
        try:
            with open(file_path, "r", encoding="utf-8", errors="replace") as f:
                content = f.read(50_000)
            if len(content) == 50_000:
                content += "\n[... file truncated at 50 KB ...]"
            return content
        except Exception as e:
            return f"Error: {e}"

    if name == "write_file":
        file_path = os.path.join(repo_path, inputs["path"])
        os.makedirs(os.path.dirname(file_path) or repo_path, exist_ok=True)
        with open(file_path, "w", encoding="utf-8") as f:
            f.write(inputs["content"])
        return f"Written: {inputs['path']}"

    if name == "run_bash":
        command = inputs["command"].strip()
        allowed = any(command == p.strip() or command.startswith(p) for p in SAFE_COMMAND_PREFIXES)
        if not allowed:
            return f"Error: command not allowed. Allowed prefixes: git, dotnet, ls, find, cat, grep, echo, pwd, head, tail"
        result = subprocess.run(
            command, shell=True, capture_output=True, text=True, cwd=repo_path
        )
        output = result.stdout
        if result.stderr:
            output += f"\nstderr: {result.stderr}"
        return output[:10_000] or "(no output)"

    if name == "create_pull_request":
        branch = inputs["branch"]
        pr_branch_ref[0] = branch
        result = subprocess.run([
            "gh", "pr", "create",
            "--repo", repo,
            "--title", inputs["title"],
            "--body", inputs["body"],
            "--base", inputs["base"],
            "--head", branch,
        ], capture_output=True, text=True)
        if result.returncode != 0:
            return f"Error creating PR: {result.stderr}"
        return result.stdout.strip() or "PR created."

    if name == "comment_on_issue":
        result = subprocess.run([
            "gh", "issue", "comment", issue_number,
            "--repo", repo,
            "--body", inputs["body"],
        ], capture_output=True, text=True)
        if result.returncode != 0:
            return f"Error posting comment: {result.stderr}"
        return "Comment posted."

    return f"Unknown tool: {name}"


def main():
    client = Anthropic(api_key=os.environ["FOXSYS_AGENTS_API_KEY"])
    repo = os.environ["TARGET_REPO"]
    issue_number = os.environ["ISSUE_NUMBER"]
    base_branch = os.environ.get("BASE_BRANCH", "main")
    issue_title = os.environ.get("ISSUE_TITLE", "")
    issue_body = os.environ.get("ISSUE_BODY", "")

    pr_branch = f"fix/issue-{issue_number}"
    subprocess.run(["git", "-C", "repo", "checkout", "-b", pr_branch], check=True)

    pr_branch_ref = [pr_branch]

    messages = [{
        "role": "user",
        "content": (
            f"Repository: `{repo}`\n"
            f"Issue #{issue_number}: **{issue_title}**\n\n"
            f"{issue_body}\n\n"
            f"Working branch: `{pr_branch}` (based on `{base_branch}`)\n\n"
            "Please resolve this issue. Start by exploring the repository structure."
        ),
    }]

    for turn in range(MAX_TURNS):
        response = client.messages.create(
            model="claude-sonnet-4-6",
            max_tokens=8192,
            thinking={"type": "adaptive"},
            system=SYSTEM,
            tools=TOOLS,
            messages=messages,
        )
        messages.append({"role": "assistant", "content": response.content})

        if response.stop_reason == "end_turn":
            break

        if response.stop_reason == "tool_use":
            tool_results = []
            done = False
            for block in response.content:
                if block.type == "tool_use":
                    result_content = execute_tool(
                        block.name, block.input,
                        repo, issue_number, base_branch, pr_branch_ref
                    )
                    tool_results.append({
                        "type": "tool_result",
                        "tool_use_id": block.id,
                        "content": result_content,
                    })
                    if block.name in ("create_pull_request", "comment_on_issue"):
                        if block.name == "create_pull_request":
                            done = True
            messages.append({"role": "user", "content": tool_results})
            if done:
                break

    # Fallback: if agent wrote commits but never called create_pull_request, open the PR now
    ahead = subprocess.run(
        ["git", "-C", "repo", "log", f"origin/{base_branch}..HEAD", "--oneline"],
        capture_output=True, text=True,
    ).stdout.strip()
    pr_exists = subprocess.run(
        ["gh", "pr", "list", "--repo", repo, "--head", pr_branch_ref[0], "--json", "number", "--jq", ".[0].number"],
        capture_output=True, text=True,
    ).stdout.strip()

    if ahead and not pr_exists:
        subprocess.run(["git", "-C", "repo", "push", "origin", pr_branch_ref[0]], check=True)
        subprocess.run([
            "gh", "pr", "create",
            "--repo", repo,
            "--title", f"fix: resolve issue #{issue_number} — {issue_title}",
            "--body", f"Automatically generated by Foxsys Agents issue-resolver.\n\nResolves #{issue_number}",
            "--base", base_branch,
            "--head", pr_branch_ref[0],
        ])

    _write_summary(
        f"## Issue Resolver — #{issue_number}: {issue_title}\n\n"
        f"Agent ran for up to {MAX_TURNS} turns. Check the issue and PR for results."
    )


def _write_summary(content):
    path = os.environ.get("GITHUB_STEP_SUMMARY")
    if path:
        with open(path, "a", encoding="utf-8") as f:
            f.write(content + "\n")


if __name__ == "__main__":
    main()
