import os
import subprocess
from anthropic import Anthropic

SYSTEM = """You are a software architect specialized in API contracts and interface design for .NET C# systems.

Your job is to analyze a C# repository and generate interface/contract files in the `contracts/` directory.

These contracts are critical for team collaboration — they define the public API surface that other modules and services depend on.

You have access to tools to read the codebase and write contract files.

Your workflow:
1. Use `list_directory` to explore the repository structure
2. Use `read_file` to read source files and understand the existing interfaces, services, and DTOs
3. Use `write_file` to create or update files in `contracts/` directory
4. When done, call `finish` with a summary

What to generate in `contracts/`:
- `contracts/interfaces/` — C# interface files (IServiceName.cs) extracted from or aligned with service implementations
- `contracts/dtos/` — Request/response DTO classes used across module boundaries
- `contracts/README.md` — explains what the contracts are and how to use them

Rules:
- Interfaces must match the actual implementation signatures — do not invent methods
- DTOs must match what is actually used in controllers and services
- Use correct C# syntax with proper namespaces
- If contracts already exist, update them to match any changes in the code"""

TOOLS = [
    {
        "name": "list_directory",
        "description": "List files and directories at the given path within the repository.",
        "input_schema": {
            "type": "object",
            "properties": {
                "path": {"type": "string", "description": "Relative path within the repo"},
            },
            "required": ["path"],
        },
    },
    {
        "name": "read_file",
        "description": "Read the contents of a file within the repository.",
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
        "description": "Write or overwrite a file in the contracts/ directory.",
        "input_schema": {
            "type": "object",
            "properties": {
                "path": {
                    "type": "string",
                    "description": "Relative path (must start with 'contracts/')",
                },
                "content": {"type": "string", "description": "Full file content"},
            },
            "required": ["path", "content"],
        },
    },
    {
        "name": "finish",
        "description": "Signal that contract generation is complete.",
        "input_schema": {
            "type": "object",
            "properties": {
                "summary": {"type": "string", "description": "Brief summary of what was generated"},
            },
            "required": ["summary"],
        },
    },
]

MAX_TURNS = 20


def execute_tool(name, inputs):
    repo_path = "repo"

    if name == "list_directory":
        path = os.path.join(repo_path, inputs["path"])
        result = subprocess.run(
            ["find", path, "-maxdepth", "3", "-not", "-path", "*/.*", "-not", "-path", "*/bin/*", "-not", "-path", "*/obj/*"],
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
            return f"Error reading file: {e}"

    if name == "write_file":
        path = inputs["path"]
        if not path.startswith("contracts/"):
            return "Error: write_file only allows paths under contracts/"
        file_path = os.path.join(repo_path, path)
        os.makedirs(os.path.dirname(file_path), exist_ok=True)
        with open(file_path, "w", encoding="utf-8") as f:
            f.write(inputs["content"])
        return f"Written: {path}"

    if name == "finish":
        return inputs.get("summary", "Done.")

    return f"Unknown tool: {name}"


def main():
    client = Anthropic(api_key=os.environ["FOXSYS_AGENTS_API_KEY"])
    repo = os.environ["TARGET_REPO"]
    branch = os.environ["TARGET_BRANCH"]
    base_branch = os.environ.get("BASE_BRANCH", "main")

    result = subprocess.run(
        ["git", "diff", "HEAD~1", "HEAD", "--name-only"],
        capture_output=True, text=True, cwd="repo"
    )
    changed_files = result.stdout.strip()

    messages = [{
        "role": "user",
        "content": (
            f"Repository: `{repo}`\nBranch: `{branch}`\n\n"
            f"Files changed in this push:\n```\n{changed_files or '(none)'}\n```\n\n"
            "Please explore the repository and generate or update interface/contract files in `contracts/`."
        ),
    }]

    summary = "No contract changes."
    for _ in range(MAX_TURNS):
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
            for block in response.content:
                if block.type == "tool_use":
                    result_content = execute_tool(block.name, block.input)
                    tool_results.append({
                        "type": "tool_result",
                        "tool_use_id": block.id,
                        "content": result_content,
                    })
                    if block.name == "finish":
                        summary = block.input.get("summary", "Contracts updated.")
            messages.append({"role": "user", "content": tool_results})

            if any(b.type == "tool_use" and b.name == "finish" for b in response.content):
                break

    _commit_and_pr(repo, branch, base_branch, summary)
    _write_summary(f"## Contract Generator — `{branch}`\n\n{summary}")


def _commit_and_pr(repo, branch, base_branch, summary):
    result = subprocess.run(
        ["git", "-C", "repo", "status", "--porcelain", "contracts/"],
        capture_output=True, text=True,
    )
    if not result.stdout.strip():
        print("No contract changes to commit.")
        return

    sha = subprocess.run(
        ["git", "-C", "repo", "rev-parse", "--short", "HEAD"],
        capture_output=True, text=True,
    ).stdout.strip()

    pr_branch = f"contracts/auto-{sha}"
    subprocess.run(["git", "-C", "repo", "checkout", "-b", pr_branch], check=True)
    subprocess.run(["git", "-C", "repo", "add", "contracts/"], check=True)
    subprocess.run(
        ["git", "-C", "repo", "commit", "-m", f"contracts: auto-generate interfaces [{sha}]"],
        check=True,
    )
    subprocess.run(["git", "-C", "repo", "push", "origin", pr_branch], check=True)
    subprocess.run([
        "gh", "pr", "create",
        "--repo", repo,
        "--title", f"contracts: auto-generated interface update [{sha}]",
        "--body", f"Automatically generated by the Foxsys Agents contract-generator.\n\n{summary}",
        "--base", base_branch,
        "--head", pr_branch,
    ])


def _write_summary(content):
    path = os.environ.get("GITHUB_STEP_SUMMARY")
    if path:
        with open(path, "a", encoding="utf-8") as f:
            f.write(content + "\n")


if __name__ == "__main__":
    main()
