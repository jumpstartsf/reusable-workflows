#!/usr/bin/env python3
"""List what a repo says about how to run it. Reads files, runs nothing.

    python3 scan.py <repo>

Prints Markdown: version pins, lock files, services, system packages, CI
commands and env var names, each with the file it came from. It finds the
evidence; deciding between files that disagree is up to the reader.
"""
import json
import re
import subprocess
import sys
from collections import defaultdict
from pathlib import Path

SKIP = {"node_modules", "vendor", ".git", "dist", "build", "target", ".venv", "venv", "testdata", "fixtures"}
LOCKS = {
    "pnpm-lock.yaml": "pnpm", "package-lock.json": "npm", "yarn.lock": "yarn", "bun.lock": "bun", "bun.lockb": "bun",
    "uv.lock": "uv", "poetry.lock": "poetry", "Pipfile.lock": "pipenv", "requirements.txt": "pip", "pdm.lock": "pdm",
    "go.sum": "go", "Cargo.lock": "cargo", "Gemfile.lock": "bundler", "composer.lock": "composer", "mix.lock": "mix",
    "pom.xml": "maven", "gradlew": "gradle", "packages.lock.json": "nuget", "pubspec.lock": "flutter/dart",
}
PINS = {
    ".nvmrc", ".node-version", ".python-version", ".ruby-version", ".tool-versions", "mise.toml", ".mise.toml",
    "runtime.txt", "rust-toolchain", "rust-toolchain.toml", "global.json", ".java-version", ".php-version", ".sdkmanrc",
}
INSIDE = [  # version pins inside larger files
    ("package.json", r'"(?:node|pnpm|npm|yarn|bun|packageManager)"\s*:\s*"[^"]+"'),
    ("go.mod", r"^(?:go|toolchain) .+$"),
    ("pyproject.toml", r'^requires-python\s*=.*$'),
    ("Gemfile", r'^ruby .+$'),
    ("composer.json", r'"(?:php|ext-[\w]+)"\s*:\s*"[^"]+"'),
    ("pom.xml", r"<(?:java\.version|maven\.compiler\.release)>[^<]+"),
]
ENV_USE = re.compile(
    r"""process\.env\.([A-Z][A-Z0-9_]+)|process\.env\[['"]([A-Z][A-Z0-9_]+)|import\.meta\.env\.([A-Z][A-Z0-9_]+)
      |(?:os\.getenv|os\.environ\.get|os\.Getenv|os\.LookupEnv|env::var|getenv|\benv|ENV\.fetch|envbool|envint)\(\s*['"]([A-Z][A-Z0-9_]+)
      |(?:os\.environ|ENV)\[['"]([A-Z][A-Z0-9_]+)""", re.X)
CODE = {".js", ".mjs", ".cjs", ".ts", ".tsx", ".jsx", ".py", ".go", ".rb", ".rs", ".php", ".java", ".kt", ".ex", ".exs", ".cs", ".erb", ".yml"}
SERVICE = re.compile(r"\b(postgres|postgis|pgvector|timescaledb|mysql|mariadb|redis|valkey|memcached|mongo|elasticsearch|opensearch|"
                     r"rabbitmq|kafka|clickhouse|minio|localstack|mailhog|mailpit|meilisearch|typesense|nats|cassandra|chrome|selenium)\b", re.I)


def files(root: Path) -> list[Path]:
    out = subprocess.run(["git", "-C", str(root), "ls-files", "-co", "--exclude-standard", "-z"], capture_output=True)
    names = [n for n in out.stdout.decode(errors="replace").split("\0") if n]
    return [Path(n) for n in names if not SKIP & set(Path(n).parts[:-1]) and (root / n).is_file()]


def main() -> None:
    root = Path(sys.argv[1] if len(sys.argv) > 1 else ".").resolve()
    all_files = files(root)
    if not all_files:
        sys.exit(f"{root} isn't a Git repo with files in it.")

    def text(p: Path) -> str:
        try:
            return (root / p).read_text(encoding="utf-8", errors="replace") if (root / p).stat().st_size < 1_000_000 else ""
        except OSError:
            return ""

    def section(title: str, rows: list[str], none: str = "None found.") -> None:
        print(f"\n## {title}\n")
        print("\n".join(f"- {r}" for r in rows) if rows else none)

    print(f"# {root.name}: what the repo says about running it")

    rules = []
    for p in all_files:
        if p.name in {"AGENTS.md", "CLAUDE.md", "CONTRIBUTING.md"}:
            for i, line in enumerate(text(p).splitlines(), 1):
                if re.search(r"\b(AI|LLMs?|agents?|copilot|generated)\b", line) and re.search(r"\b(not|never|refuse|forbid\w*|don't|closed)\b", line, re.I):
                    rules.append(f"`{p}:{i}` {line.strip()[:220]}")
            if len(text(p).split()) < 60 and "http" in text(p):
                rules.append(f"`{p}` is little more than a link, so its rules are somewhere else")
    section("Rules about AI-written changes (read these first)", rules[:12], "No rule found in the repo. That isn't permission: say so in the report.")

    setup = [f"`{p}`" for p in all_files if ".devcontainer" in p.parts
             or re.search(r"(^|/)(docker-)?compose[^/]*\.ya?ml$|(^|/)(Dockerfile|Containerfile)[^/]*$|\.Dockerfile$", str(p))
             or p.name in {"Makefile", "justfile", "Taskfile.yml", "Procfile", "Procfile.dev", "Tiltfile", "flake.nix", "devbox.json"}
             or str(p) in {"bin/setup", "bin/dev", "script/setup", "scripts/setup.sh"}]
    section("Setup files already here", setup[:60])

    scripts = [f"`{p}`" for p in all_files if p.suffix in {".sh", ".ps1"} and (len(p.parts) == 1 or p.parts[0] in {"bin", "script", "scripts", "build", "dev"})]
    for p in all_files:
        if p.name in {"package.json", "composer.json"}:
            try:
                names = json.loads(text(p)).get("scripts") or {}
            except (ValueError, AttributeError):
                continue
            if names:
                scripts.append(f"`{p}` scripts: {', '.join(names)[:500]}")
    section("Scripts (read the ones that build, start or test)", scripts[:40])

    pins = []
    for p in all_files:
        if p.name in PINS:
            pins.append(f"`{p}`: {' '.join(text(p).split())[:120]}")
        for name, pattern in INSIDE:
            if p.name == name:
                pins += [f"`{p}`: {m.strip()}" for m in re.findall(pattern, text(p), re.M)]
    for p in all_files:
        if re.search(r"(Dockerfile|Containerfile)", p.name):
            body = text(p)
            pins += [f"`{p}`: {m.strip()}" for m in re.findall(r"^(?:FROM|ARG \w*VERSION\w*=).*$", body, re.M)]
    section("Version pins", pins[:80])

    projects = defaultdict(list)
    for p in all_files:
        if p.name in LOCKS:
            projects[str(p.parent)].append(f"{LOCKS[p.name]} (`{p.name}`)")
    section("Projects and package managers", [f"`{d}/`: {', '.join(v)}" for d, v in sorted(projects.items())][:40])

    js_locks = {"pnpm-lock.yaml", "package-lock.json", "yarn.lock", "bun.lock", "bun.lockb"}
    for d in sorted({p.parent for p in all_files if p.name in js_locks}):
        found = sorted(p.name for p in all_files if p.parent == d and p.name in js_locks)
        if len(found) > 1:
            print(f"\n`{d}/` has competing lock files: {', '.join(found)}. Use the one CI or the Dockerfile uses.")

    ci = [p for p in all_files if re.search(r"^(\.github|\.forgejo|\.gitea)/workflows/.*\.ya?ml$|(^|/)(\.gitlab-ci\.yml|\.travis\.yml|Jenkinsfile|azure-pipelines\.yml|bitbucket-pipelines\.yml)$|^\.circleci/config\.yml$|^\.buildkite/", str(p))]
    testing = [p for p in ci if re.search(r"\b(test|spec|check|lint)", text(p), re.I)]
    section("CI files that test or check (read the one that runs the tests in full)", [f"`{p}`" + ("" if len(p.parts) == 1 or p.parts[0].startswith(".") else " (not in the repo's root, so it probably never runs)") for p in testing])
    pinned = []
    for p in ci:
        for i, line in enumerate(text(p).splitlines(), 1):
            if re.search(r"^\s*-?\s*((node|python|ruby|go|php|java|dotnet|bun)-version|version|php|image)\s*:", line) and "uses:" not in line:
                pinned.append(f"`{p}:{i}` {line.strip()}")
    section("Versions and images in CI", list(dict.fromkeys(pinned))[:50])

    services = []
    for p in all_files:
        if p in ci or re.search(r"compose[^/]*\.ya?ml$", p.name):
            services += [f"`{p}`: {m.strip()}" for m in re.findall(r"^\s*image:\s*(.+)$", text(p), re.M) if SERVICE.search(m)]
    section("Databases and other services", list(dict.fromkeys(services))[:40])

    settings = []
    for p in all_files:
        if re.search(r"compose[^/]*\.ya?ml$", p.name):
            block, depth, rows = "", 0, []
            for line in [*text(p).splitlines(), "end:"]:
                body = re.sub(r"\s+#.*$", "", line).strip()
                indent = len(line) - len(line.lstrip())
                if not body or body.startswith("#"):
                    continue
                if block and (indent < depth or (indent == depth and not body.startswith("-"))):
                    if rows:
                        settings.append(f"`{p}` {block}: {', '.join(rows)[:600]}")
                    block, rows = "", []
                if block:
                    entry = body.lstrip("- ").strip("\"'")
                    rows.append(re.split(r"[=:]", entry)[0] if block == "environment" else entry)
                elif body in {"environment:", "ports:"}:
                    block, depth = body[:-1], indent
    section("Env var names and ports in compose files", list(dict.fromkeys(settings))[:30])

    packages = []
    for p in all_files:
        if p in ci or re.search(r"(Dockerfile|Containerfile)", p.name):
            joined = re.sub(r"\\\s*\n\s*(#[^\n]*\n\s*)*", " ", text(p))
            for m in re.findall(r"(?:apt-get|apt|apk)\b[^&|;\n]*?\b(?:install|add)\b([^&|;\n]*)", joined):
                names = [w for w in m.split() if not w.startswith("-")]
                if names:
                    packages.append(f"`{p}`: {' '.join(names)[:300]}")
            packages += [f"`{p}`: {m.strip()[:200]}" for m in re.findall(r"(docker-php-ext-install[^&\n]*|extensions:.*)", joined)]
    section("System packages", list(dict.fromkeys(packages))[:40])

    examples = [p for p in all_files if re.search(r"^\.env.*(example|sample|template|dist)|^(example|sample)\.env", p.name)]
    known = set()
    for p in examples:
        known |= set(re.findall(r"^#?\s*([A-Z][A-Z0-9_]+)\s*=", text(p), re.M))
    used = defaultdict(set)
    for p in all_files:
        if p.suffix in CODE and not re.search(r"(^|/)(tests?|spec|__tests__)/|\.(test|spec)\.", str(p)):
            for m in ENV_USE.finditer(text(p)):
                used[next(g for g in m.groups() if g)].add(str(p))
    section("Env var examples", [f"`{p}`" for p in examples])
    missing = sorted(set(used) - known)
    print(f"\n{len(used)} env vars are read in code; {len(missing)} of them are in no example file:")
    print(", ".join(f"`{n}`" for n in missing[:120]) or "none")

    watch = []
    if (root / ".gitmodules").exists():
        watch.append("Git submodules: `.gitmodules`")
    if any("filter=lfs" in text(p) for p in all_files if p.name == ".gitattributes"):
        watch.append("Git LFS files")
    for p in all_files:
        if p.name in {".npmrc", ".yarnrc.yml", "pip.conf", "nuget.config", "auth.json", ".bundle/config"} and re.search(r"registry|index-url|authToken|source", text(p), re.I):
            watch.append(f"May use a private package registry: `{p}`")
    for p in all_files:
        if p.name in {"Makefile", "justfile", "package.json", "config.yml", "database.yml"} or p.suffix in {".toml", ".env"}:
            for i, line in enumerate(text(p).splitlines(), 1):
                if re.search(r"(postgres|mysql|redis|mongodb)[\w+]*://[^\s\"']*(localhost|127\.0\.0\.1)", line):
                    watch.append(f"Database address fixed to localhost: `{p}:{i}`")
    if any("host.docker.internal" in text(p) or "docker.sock" in text(p) for p in all_files if "compose" in p.name):
        watch.append("Compose reaches the host or the Docker socket")
    for p in all_files:
        if p.suffix == ".go":
            for i, line in enumerate(text(p).splitlines(), 1):
                m = re.match(r"//go:embed\s+(?:all:)?([\w./-]+)", line)
                if m and not any(str(f).startswith(str(p.parent / m[1])) for f in all_files):
                    watch.append(f"`{p}:{i}` embeds `{m[1]}`, which isn't in Git: build it before compiling or testing")
    section("Things that often break a container", watch[:30])


if __name__ == "__main__":
    try:
        main()
    except BrokenPipeError:
        pass
