import os
import re
import sys
import time
import json
import difflib
import shutil
import subprocess
from pathlib import Path
import pandas as pd
from dotenv import load_dotenv

import lizard
from tree_sitter import Language, Parser
import tree_sitter_java as ts_java
import tree_sitter_javascript as ts_js
import tree_sitter_typescript as ts_ts
import tree_sitter_python as ts_py
import tree_sitter_ruby as ts_rb

from google import genai
from google.genai import types

# =====================================================================
# PRÉ-INSTALAÇÃO COMPLETA DAS DEPENDÊNCIAS DE TESTE (PYTHON)
# =====================================================================
def ensure_all_test_dependencies():
    """Garante de uma vez só todas as dependências exigidas pelas suítes do Marshmallow, Flask, Requests, etc."""
    pkgs = [
        "pytest>=8.0.0", "attrs", "py", "more-itertools", "pluggy",
        "iniconfig", "packaging", "six", "pytz", "simplejson",
        "python-dateutil", "werkzeug<3.0", "jinja2", "itsdangerous",
        "click", "blinker", "urllib3", "certifi", "idna", "charset-normalizer"
    ]
    missing = []
    for mod in ["pytest", "attr", "py", "pytz", "simplejson", "more_itertools", "pluggy", "iniconfig", "packaging", "six"]:
        try:
            __import__(mod)
        except ImportError:
            missing.append(mod)

    # Verifica se werkzeug é < 3.0 para o url_quote do Flask
    try:
        import werkzeug
        if int(werkzeug.__version__.split(".")[0]) >= 3:
            missing.append("werkzeug<3.0")
    except Exception:
        missing.append("werkzeug<3.0")

    if missing:
        print(f"[INIT] Instalando suite completa de dependências de teste no Python ativo...")
        subprocess.run([sys.executable, "-m", "pip", "install", "-q", "-U"] + pkgs, check=False)

ensure_all_test_dependencies()

# =====================================================================
# CONFIGURATION & REPO REGISTRY
# =====================================================================
load_dotenv()
API_KEY = os.getenv("GEMINI_API_KEY")
if not API_KEY:
    raise ValueError("GEMINI_API_KEY não encontrada no arquivo .env!")

client = genai.Client(api_key=API_KEY)

def get_working_gemini_model(client_instance: genai.Client) -> str:
    """Verifica e seleciona o modelo Gemini ativo na sua chave para evitar erros 404."""
    env_model = os.getenv("GEMINI_MODEL")
    candidates = []
    if env_model:
        candidates.append(env_model)
    candidates.extend(["gemini-3.5-flash"])

    seen = set()
    unique = [x for x in candidates if x and not (x in seen or seen.add(x))]

    for m in unique:
        try:
            resp = client_instance.models.generate_content(model=m, contents="ping")
            if resp and resp.text:
                return m
        except Exception:
            continue

    return unique[0] if unique else "gemini-3.5-flash"

MODEL_NAME = get_working_gemini_model(client)
print(f"[GEMINI] Modelo ativo configurado: {MODEL_NAME}")

DATASET_DIR = Path("./dataset2")
META_CSV = Path("./scenarios_metadata.csv")
EVAL_CSV = Path("./resolutions_evaluation-ds2.csv")

# Instalação limpa do Bundler para Ruby (evita conflitos em /var/lib/gems/)
BUNDLE_INSTALL_CMD = (
    "bundle config set --local path 'vendor/bundle' 2>/dev/null; "
    "bundle config set --local without 'development lint rubocop docs' 2>/dev/null; "
    "bundle install --jobs 4"
)

# Instalação rápida para repositórios JavaScript / Node.js
NPM_INSTALL_CMD = "npm install --prefer-offline --no-audit --legacy-peer-deps 2>/dev/null || npm install --legacy-peer-deps"

REPO_CONFIGS = {
    # Python (pytest com --assert=plain)
    "marshmallow": {"install": None, "test": "pytest -q --assert=plain"},
    "flask": {"install": None, "test": "pytest -q --assert=plain"},
    "click": {"install": None, "test": "pytest -q --assert=plain"},
    "requests": {"install": None, "test": "pytest -q --assert=plain"},
    "thefuck": {"install": None, "test": "pytest -q --assert=plain"},
    "httpie": {"install": None, "test": "pytest -q --assert=plain"},
    "thealgorithms-python": {"install": None, "test": "pytest -q --assert=plain"},
    "Python": {"install": None, "test": "pytest -q --assert=plain"},
    "youtube-dl": {"install": None, "test": "pytest -q --assert=plain"},
    "ansible": {"install": None, "test": "pytest -q --assert=plain test/units/"},

    # JavaScript / TypeScript (Jest, Mocha, QUnit)
    "react-router": {"install": NPM_INSTALL_CMD, "test": "npm test --"},
    "redux": {"install": NPM_INSTALL_CMD, "test": "npm test --"},
    "axios": {"install": NPM_INSTALL_CMD, "test": "npm test --"},
    "express": {"install": NPM_INSTALL_CMD, "test": "npm test --"},
    "lodash": {"install": NPM_INSTALL_CMD, "test": "npm test --"},
    "moment": {"install": NPM_INSTALL_CMD, "test": "npm test --"},
    "json-server": {"install": NPM_INSTALL_CMD, "test": "npm test --"},
    "chartjs": {"install": NPM_INSTALL_CMD, "test": "npm test --"},
    "socketio": {"install": NPM_INSTALL_CMD, "test": "npm test --"},
    "d3": {"install": NPM_INSTALL_CMD, "test": "npm test --"},
    "jquery": {"install": NPM_INSTALL_CMD, "test": "npm test --"},
    "yarn": {"install": NPM_INSTALL_CMD, "test": "npm test --"},
    "30-seconds-of-code": {"install": NPM_INSTALL_CMD, "test": "npm test --"},
    "validatorjs": {"install": NPM_INSTALL_CMD, "test": "npm test --"},
}

LANG_JAVA = Language(ts_java.language())
LANG_JS = Language(ts_js.language())
LANG_TS = Language(ts_ts.language_typescript())
LANG_TSX = Language(ts_ts.language_tsx())
LANG_PY = Language(ts_py.language())
LANG_RB = Language(ts_rb.language())

INSTALLED_REPOS = set()

# =====================================================================
# FILTRO DE ARQUIVOS DE PRODUÇÃO
# =====================================================================

def is_test_or_config_file(file_path: str) -> bool:
    """Garante que APENAS código-fonte de produção seja avaliado para testes."""
    if not file_path:
        return True

    path_obj = Path(file_path.replace("\\", "/"))
    parts_lower = [p.lower() for p in path_obj.parts]
    name_lower = path_obj.name.lower()
    stem_lower = path_obj.stem.lower()
    ext_lower = path_obj.suffix.lower()

    # 1. Extensões que NÃO representam código executável de produção
    NON_CODE_EXTENSIONS = {
        ".json", ".yaml", ".yml", ".toml", ".xml", ".ini", ".cfg", ".conf",
        ".properties", ".lock", ".md", ".markdown", ".rst", ".txt", ".csv",
        ".sh", ".bash", ".bat", ".ps1", ".svg", ".png", ".jpg", ".jpeg",
        ".html", ".css", ".scss", ".less", ".sql", ".graphql", ".proto",
        ".gradle", ".gemspec"
    }
    if ext_lower in NON_CODE_EXTENSIONS:
        return True

    # 2. Arquivos de configuração específicos conhecidos
    EXACT_CONFIG_FILES = {
        "setup.py", "setup.cfg", "conftest.py", "conf.py", "pyproject.toml", "tox.ini",
        "package.json", "package-lock.json", "tsconfig.json", "yarn.lock",
        "gemfile", "gemfile.lock", "rakefile",
        "pom.xml", "build.gradle", "settings.gradle", "gradlew",
        "dockerfile", "makefile", "license", "authors", "contributors",
        "webpack.config.js", "webpack.config.ts", "jest.config.js", "jest.config.ts",
        "babel.config.js", "rollup.config.js", "vite.config.js", "vite.config.ts",
        ".eslintrc.js", ".eslintrc.json", "prettier.config.js", ".rubocop.yml"
    }
    if name_lower in EXACT_CONFIG_FILES or name_lower.startswith("."):
        return True

    if any(term in stem_lower for term in [".config", "-config", "_config", "config."]):
        return True

    # 3. Diretórios de documentação, exemplos, assets ou testes
    NON_PRODUCTION_DIR_PATTERNS = {
        "docs", "doc", "documentation", "docs-src", "examples", "example",
        "demo", "demos", "sample", "samples", "tutorial", "tutorials",
        "website", "site", "benchmarks", "benchmark", "tools", "scripts",
        "test", "tests", "testing", "spec", "specs", "__tests__", "__test__",
        "fixtures", "fixture", "mock", "mocks", "test_suite", "testsuite"
    }
    if any(part in NON_PRODUCTION_DIR_PATTERNS for part in parts_lower[:-1]):
        return True

    # 4. Padrões específicos de arquivos de teste, stubs e mocks
    if any(term in stem_lower for term in [
        ".test", ".spec", "-test", "_test", "test-", "test_", "-stub", "_stub", "stub-", "stub_", "mock"
    ]):
        return True

    # Java
    if ext_lower in [".java", ".kt"]:
        if any(name_lower.endswith(sfx) for sfx in ["test.java", "tests.java", "testcase.java", "it.java"]):
            return True
        if "src/test" in "/".join(parts_lower):
            return True

    # Python
    if ext_lower in [".py", ".pyi"]:
        if name_lower.startswith("test_") or name_lower.endswith("_test.py") or name_lower in ["conftest.py", "conf.py"]:
            return True

    # Ruby
    if ext_lower == ".rb":
        if (name_lower.endswith("_spec.rb") or name_lower.endswith("_test.rb") or
            name_lower.startswith("test_") or name_lower.startswith("spec_")):
            return True

    # JavaScript / TypeScript
    if ext_lower in [".js", ".jsx", ".ts", ".tsx", ".mjs", ".cjs"]:
        if any(term in name_lower for term in [".test.", ".spec.", "-test.", "_test."]):
            return True

    return False

# =====================================================================
# MONOREPO / SUBPACKAGE LOCATOR (JS/TS)
# =====================================================================

def find_subpackage_dir(repo_dir: str, file_path: str) -> str | None:
    parts = Path(file_path).parts
    for i in range(len(parts) - 1, 0, -1):
        candidate = os.path.join(*parts[:i])
        if os.path.isfile(os.path.join(repo_dir, candidate, "package.json")):
            return candidate
    return None

def get_subpackage_scripts(pkg_dir: str) -> dict:
    pkg_json = os.path.join(pkg_dir, "package.json")
    if not os.path.isfile(pkg_json):
        return {}
    try:
        with open(pkg_json, "r", encoding="utf-8") as f:
            return json.load(f).get("scripts", {})
    except Exception:
        return {}

def ensure_shared_jest_config(repo_dir: str):
    shared_jest = Path(repo_dir) / "jest" / "jest.config.shared.js"
    if not shared_jest.exists():
        try:
            shared_jest.parent.mkdir(parents=True, exist_ok=True)
            shared_jest.write_text("module.exports = { testEnvironment: 'node' };\n", encoding="utf-8")
        except Exception:
            pass

# =====================================================================
# SUBPROCESS EXECUTION & ENVIRONMENT
# =====================================================================

def get_augmented_env() -> dict:
    env = os.environ.copy()
    user_home = Path.home()
    venv_bin = str(Path(sys.executable).parent)

    candidate_paths = [
        venv_bin,
        str(user_home / ".rbenv" / "shims"),
        str(user_home / ".rbenv" / "bin"),
        str(user_home / ".rvm" / "bin"),
        str(user_home / ".asdf" / "shims"),
        str(user_home / ".asdf" / "bin"),
        str(user_home / ".sdkman" / "candidates" / "maven" / "current" / "bin"),
        str(user_home / ".local" / "bin"),
        "/opt/homebrew/bin",
        "/opt/homebrew/opt/openjdk/bin",
        "/usr/local/bin",
        "/usr/bin",
        "/bin",
    ]

    for tool in ["bundle", "gem", "ruby", "mvn", "java", "pytest", "python3", "npm", "npx", "node"]:
        tool_loc = shutil.which(tool)
        if tool_loc:
            candidate_paths.append(str(Path(tool_loc).parent))

    curr_path = env.get("PATH", "")
    existing_paths = curr_path.split(os.pathsep)
    new_paths = [p for p in candidate_paths if os.path.exists(p) and p not in existing_paths]

    env["PATH"] = os.pathsep.join(new_paths + existing_paths)
    env["BUNDLER_VERSION"] = "2.4.22"
    env["CI"] = "true"
    env["CONTINUOUS_INTEGRATION"] = "true"
    env["npm_config_yes"] = "true"

    return env

def run_cmd(cmd: str, cwd: str, timeout: int = 60) -> tuple[bool, str]:
    if not cmd:
        return True, ""
    try:
        shell_exec = "/bin/bash" if os.path.exists("/bin/bash") else None
        proc = subprocess.run(
            cmd,
            cwd=cwd,
            shell=True,
            executable=shell_exec,
            capture_output=True,
            text=True,
            timeout=timeout,
            env=get_augmented_env()
        )
        output = (proc.stdout or "") + "\n" + (proc.stderr or "")
        return proc.returncode == 0, output
    except subprocess.TimeoutExpired:
        return False, "TIMEOUT"
    except Exception as e:
        return False, str(e)

def normalize_lines(text: str) -> list[str]:
    return [line.strip() for line in text.splitlines() if line.strip()]

def get_line_provenance(target_lines: list[str], a_lines: list[str], b_lines: list[str]) -> tuple[float, float, float]:
    total = len(target_lines)
    if total == 0:
        return 0.0, 0.0, 0.0
    set_a, set_b = set(a_lines), set(b_lines)
    c_a = sum(1 for L in target_lines if L in set_a)
    c_b = sum(1 for L in target_lines if L in set_b)
    c_new = sum(1 for L in target_lines if L not in set_a and L not in set_b)
    return round(c_a / total, 3), round(c_b / total, 3), round(c_new / total, 3)

def get_sexp(node) -> str:
    if not node.children:
        return node.type
    return f"({node.type} {' '.join(get_sexp(c) for c in node.children)})"

def get_ast_metrics(code_m: str, code_target: str, ext: str):
    lang = None
    if ext == ".java": lang = LANG_JAVA
    elif ext == ".py": lang = LANG_PY
    elif ext == ".rb": lang = LANG_RB
    elif ext in [".ts", ".tsx"]: lang = LANG_TS
    elif ext in [".js", ".jsx"]: lang = LANG_JS

    if not lang:
        return True, 1.0 if code_m == code_target else 0.0, 0.0

    try:
        parser = Parser(lang)
        t_tree = parser.parse(bytes(code_target, "utf8"))
        m_tree = parser.parse(bytes(code_m, "utf8"))

        if ext in [".js", ".jsx"] and (t_tree.root_node.has_error or m_tree.root_node.has_error):
            parser = Parser(LANG_TSX)
            t_tree = parser.parse(bytes(code_target, "utf8"))
            m_tree = parser.parse(bytes(code_m, "utf8"))

        syntax_valid = not t_tree.root_node.has_error
        t_sexp = get_sexp(t_tree.root_node)
        m_sexp = get_sexp(m_tree.root_node)

        ast_eq = 1.0 if t_sexp == m_sexp else 0.0
        ast_sim = difflib.SequenceMatcher(None, m_sexp, t_sexp).ratio()
        return syntax_valid, ast_eq, round(ast_sim, 3)
    except Exception:
        return False, 0.0, 0.0

def parse_test_summary(log: str) -> tuple[int, int, int]:
    """Processador universal de resultados para Pytest, Jest, Mocha, QUnit, Maven, RSpec e Minitest."""
    # 1. Pytest (Python)
    if "passed" in log or "failed" in log or "error" in log:
        p_match = re.search(r"(\d+)\s+passed", log)
        f_match = re.search(r"(\d+)\s+failed", log)
        e_match = re.search(r"(\d+)\s+error(?:s)?", log)
        if p_match or f_match or e_match:
            p = int(p_match.group(1)) if p_match else 0
            f = (int(f_match.group(1)) if f_match else 0) + (int(e_match.group(1)) if e_match else 0)
            if p + f > 0:
                return p, f, p + f

    # 2. Jest (JavaScript / TypeScript)
    jest_match = re.search(r"Tests:\s+(?:(\d+)\s+failed,\s+)?(?:(\d+)\s+passed,\s+)?(\d+)\s+total", log)
    if jest_match:
        failed = int(jest_match.group(1)) if jest_match.group(1) else 0
        passed = int(jest_match.group(2)) if jest_match.group(2) else 0
        return passed, failed, int(jest_match.group(3))

    # 3. Mocha (JavaScript / Node.js)
    mocha_pass = re.search(r"(\d+)\s+passing", log)
    mocha_fail = re.search(r"(\d+)\s+failing", log)
    if mocha_pass or mocha_fail:
        p = int(mocha_pass.group(1)) if mocha_pass else 0
        f = int(mocha_fail.group(1)) if mocha_fail else 0
        if p + f > 0:
            return p, f, p + f

    # 4. Tape / QUnit (JavaScript)
    tape_total = re.search(r"#\s*tests\s+(\d+)", log)
    tape_pass = re.search(r"#\s*pass\s+(\d+)", log)
    tape_fail = re.search(r"#\s*fail\s+(\d+)", log)
    if tape_total:
        tot = int(tape_total.group(1))
        p = int(tape_pass.group(1)) if tape_pass else 0
        f = int(tape_fail.group(1)) if tape_fail else tot - p
        return p, f, tot

    # 5. RSpec (Ruby)
    rspec_match = re.search(r"(\d+)\s+examples?,\s*(\d+)\s+failures?", log)
    if rspec_match:
        total = int(rspec_match.group(1))
        failed = int(rspec_match.group(2))
        return max(0, total - failed), failed, total

    # 6. Ruby Minitest / Test::Unit
    minitest_match = re.search(r"(\d+)\s+(?:runs|tests),\s*(?:\d+\s+assertions,\s*)?(\d+)\s+failures,\s*(\d+)\s+errors", log)
    if minitest_match:
        total = int(minitest_match.group(1))
        failed = int(minitest_match.group(2)) + int(minitest_match.group(3))
        return max(0, total - failed), failed, total

    # 7. Maven Surefire (Java)
    mvn_matches = re.findall(r"Tests run:\s*(\d+),\s*Failures:\s*(\d+),\s*Errors:\s*(\d+)", log)
    if mvn_matches:
        non_zero = [m for m in mvn_matches if int(m[0]) > 0]
        if non_zero:
            last = non_zero[-1]
            tot = int(last[0])
            fail = int(last[1]) + int(last[2])
            return max(0, tot - fail), fail, tot

    return 0, 0, 0

# =====================================================================
# LOCALIZADORES DE TESTE DIRECIONADOS
# =====================================================================

EXCLUDED_DIR_PARTS = {"node_modules", "dist", "build", ".git", ".cache", "coverage", "vendor", ".venv", "__pycache__"}

def find_python_test_file(repo_dir: str, file_path: str) -> str | None:
    p = Path(file_path)
    stem = p.stem

    candidates = [
        f"tests/test_{stem}.py",
        f"test/test_{stem}.py",
        f"tests/{stem}_test.py",
        f"test/{stem}_test.py",
        f"tests/**/test_{stem}.py",
        f"test/**/test_{stem}.py",
        f"**/test_{stem}.py",
    ]
    base_path = Path(repo_dir)
    for c in candidates:
        for m in base_path.glob(c):
            if m.is_file() and not (set(m.parts) & EXCLUDED_DIR_PARTS):
                return str(m.relative_to(base_path))

    return None

def find_js_test_file(base_dir: str, file_path: str) -> str | None:
    p = Path(file_path)
    stem = p.stem
    parent_name = p.parent.name

    stems = [stem]
    if stem in ["index", "main", "base", "core", "router", "mod"]:
        stems.append(parent_name)

    candidates = []
    for s in stems:
        candidates.extend([
            f"**/{s}.test.*",
            f"**/{s}-test.*",
            f"**/{s}.spec.*",
            f"**/{s}_test.*",
            f"**/test_{s}.*",
            f"test/**/{s}.*",
            f"tests/**/{s}.*",
        ])

    base_path = Path(base_dir)
    for c in candidates:
        for m in base_path.glob(c):
            if m.is_file():
                if not (set(m.parts) & EXCLUDED_DIR_PARTS):
                    return str(m.relative_to(base_path))

    return None

def find_submodule_pom(repo_dir: str, file_path: str) -> str | None:
    parts = Path(file_path).parts
    for i in range(len(parts) - 1, 0, -1):
        candidate = os.path.join(*parts[:i])
        if os.path.isfile(os.path.join(repo_dir, candidate, "pom.xml")):
            return candidate
    return None

def build_java_targeted_cmd(repo_dir: str, file_path: str) -> tuple[str, str]:
    stem = Path(file_path).stem
    submodule = find_submodule_pom(repo_dir, file_path)

    if submodule == "javaparser-core" and os.path.isdir(os.path.join(repo_dir, "javaparser-core-testing")):
        target_module = "javaparser-core-testing"
    elif submodule == "javaparser-symbol-solver-core" and os.path.isdir(os.path.join(repo_dir, "javaparser-symbol-solver-testing")):
        target_module = "javaparser-symbol-solver-testing"
    else:
        target_module = submodule

    test_class = None
    for pattern in [f"**/{stem}Test.java", f"**/{stem}Tests.java", f"**/*{stem}*Test*.java"]:
        for m in Path(repo_dir).glob(pattern):
            if m.is_file() and not (set(m.parts) & EXCLUDED_DIR_PARTS):
                test_class = m.stem
                matched_rel = str(m.relative_to(repo_dir))
                pom_dir = find_submodule_pom(repo_dir, matched_rel)
                if pom_dir:
                    target_module = pom_dir
                break
        if test_class:
            break

    if not test_class:
        test_class = f"*{stem}*Test*"

    fast_flags = (
        "-B -DfailIfNoTests=false -Dsurefire.failIfNoSpecifiedTests=false "
        "-Dcheckstyle.skip=true -Dspotless.check.skip=true -Djacoco.skip=true "
        "-Drat.skip=true -Denforcer.skip=true -Danimal.sniffer.skip=true "
        "-Dmaven.javadoc.skip=true -Dgenerator.skip=true -Dbnd.skip=true"
    )

    if target_module:
        cmd = (
            f"mvn test-compile -pl {target_module} -am -DskipTests {fast_flags} && "
            f"mvn test -pl {target_module} -Dtest={test_class} {fast_flags}"
        )
    else:
        cmd = f"mvn test -Dtest={test_class} {fast_flags}"

    return repo_dir, cmd

def find_ruby_test_file(repo_dir: str, file_path: str) -> str | None:
    stem = Path(file_path).stem
    clean_rel = re.sub(r"^(lib|app)/", "", file_path)
    rel_stem = str(Path(clean_rel).with_suffix(""))

    candidates = [
        f"spec/{rel_stem}_spec.rb",
        f"spec/{stem}_spec.rb",
        f"spec/rubocop/cop/{rel_stem}_spec.rb",
        f"test/{rel_stem}_test.rb",
        f"test/spec_{stem}.rb",
        f"test/test_{stem}.rb",
        f"test/{stem}_test.rb",
    ]
    for c in candidates:
        target = os.path.join(repo_dir, c)
        if os.path.isfile(target):
            return c

    for g in [f"spec/**/{stem}_spec.rb", f"test/**/spec_{stem}.rb", f"test/**/test_{stem}.rb", f"test/**/{stem}_test.rb", f"spec/**/*{stem}*_spec.rb"]:
        for m in Path(repo_dir).glob(g):
            if m.is_file() and not (set(m.parts) & EXCLUDED_DIR_PARTS):
                return str(m.relative_to(repo_dir))

    return None

def build_ruby_targeted_cmd(repo_dir: str, file_path: str, default_cmd: str) -> str:
    test_file = find_ruby_test_file(repo_dir, file_path)
    if test_file:
        if test_file.endswith("_spec.rb") or "rspec" in default_cmd:
            return f"CI=true bundle exec rspec {test_file}"
        return f"CI=true bundle exec rake test TEST={test_file}"

    return default_cmd

def get_targeted_test_command(repo_dir: str, file_path: str, default_cmd: str, ext: str) -> tuple[str, str | None]:
    """Retorna (diretório_de_execução, comando_formatado) para Java, Python, JS/TS ou Ruby."""
    # 1. Java
    if ext == ".java" or "mvn" in default_cmd:
        return build_java_targeted_cmd(repo_dir, file_path)

    # 2. Python (pytest com --assert=plain)
    if ext in [".py", ".pyi"] or "pytest" in default_cmd:
        t_file = find_python_test_file(repo_dir, file_path)
        py_exec = sys.executable
        prefix = "PYTHONPATH=src:.:$PYTHONPATH"

        if t_file:
            return repo_dir, f"{prefix} {py_exec} -m pytest -q --assert=plain {t_file}"

        stem = Path(file_path).stem
        if stem in ["app", "application"] and "flask" in repo_dir.lower():
            if os.path.isfile(os.path.join(repo_dir, "tests", "test_basic.py")):
                return repo_dir, f"{prefix} {py_exec} -m pytest -q --assert=plain tests/test_basic.py"

        return repo_dir, f"{prefix} {py_exec} -m pytest -q --assert=plain -k {stem}"

    # 3. JavaScript / TypeScript (Jest, Mocha, Monorepos)
    if ext in [".js", ".jsx", ".ts", ".tsx"] or "npm" in default_cmd or "yarn" in default_cmd:
        subpkg = find_subpackage_dir(repo_dir, file_path)
        test_cwd = os.path.join(repo_dir, subpkg) if subpkg else repo_dir

        ensure_shared_jest_config(repo_dir)

        rel_file = os.path.relpath(os.path.join(repo_dir, file_path), test_cwd)
        t_file = find_js_test_file(test_cwd, rel_file)
        scripts = get_subpackage_scripts(test_cwd)

        has_jest = (
            os.path.exists(os.path.join(test_cwd, "jest.config.js")) or
            os.path.exists(os.path.join(test_cwd, "jest.config.ts")) or
            os.path.exists(os.path.join(repo_dir, "jest.config.js")) or
            os.path.exists(os.path.join(repo_dir, "jest.config.ts"))
        )

        if t_file:
            if has_jest:
                return test_cwd, f"CI=true npx jest {t_file} --watchAll=false --ci --bail --passWithNoTests"
            if "test" in scripts:
                return test_cwd, f"CI=true npm test -- {t_file} --watchAll=false --ci"
            return test_cwd, f"CI=true npx mocha {t_file}"

        return test_cwd, None

    # 4. Ruby (RSpec, Minitest, Rake)
    if ext == ".rb" or any(k in default_cmd for k in ["bundle", "rake", "rspec"]):
        return repo_dir, build_ruby_targeted_cmd(repo_dir, file_path, default_cmd)

    if "{file}" in default_cmd:
        return repo_dir, default_cmd.format(file=file_path)
    return repo_dir, default_cmd

def get_historical_resolution_time(repo_dir: str, merge_hash: str) -> int:
    success, out = run_cmd(f"git log -1 --format='%ct %P' {merge_hash}", repo_dir)
    if not success or not out.strip():
        return 0
    parts = out.strip().split()
    if len(parts) < 3:
        return 0
    m_time = int(parts[0])
    p1, p2 = parts[1], parts[2]

    _, out_p1 = run_cmd(f"git log -1 --format='%ct' {p1}", repo_dir)
    _, out_p2 = run_cmd(f"git log -1 --format='%ct' {p2}", repo_dir)
    try:
        max_parent_time = max(int(out_p1.strip()), int(out_p2.strip()))
        return max(0, m_time - max_parent_time)
    except Exception:
        return 0

def ask_llm_metrics(diff_snippet: str, target_code: str) -> dict:
    prompt = f"""You are analyzing a merge conflict resolution for an empirical research study.
DIFF OF CONFLICT:
{diff_snippet[:3000]}

RESOLVED CODE:
{target_code[:3000]}

Respond in strict JSON with exact keys:
{{
  "llm_judge_score": float (0.0 to 1.0 scale),
  "conflict_layer": int (1=Textual, 2=Syntactic, 3=Semantic, 4=Behavioral),
  "ast_location": string ("Imports", "Class", "MethodSignature", or "MethodBody"),
  "fine_pattern": string ("EditSameMC", "EditSameFd", "SameSignatureMC", or "Disjoint"),
  "arch_cohesion": int (1-5),
  "arch_coupling": int (1-5),
  "layer_adherence": int (1-5)
}}"""
    try:
        response = client.models.generate_content(
            model=MODEL_NAME, contents=prompt,
            config=types.GenerateContentConfig(response_mime_type="application/json", temperature=0.0)
        )
        raw_text = (response.text or "").strip()
        if raw_text.startswith("```"):
            raw_text = re.sub(r"^```(?:json)?\s*", "", raw_text)
            raw_text = re.sub(r"\s*```$", "", raw_text)
        return json.loads(raw_text)
    except Exception:
        return {"llm_judge_score": 0.0, "conflict_layer": 3, "ast_location": "MethodBody", "fine_pattern": "EditSameMC", "arch_cohesion": 3, "arch_coupling": 3, "layer_adherence": 3}

# =====================================================================
# MAIN PIPELINE
# =====================================================================

def main():
    global INSTALLED_REPOS
    processed_scenarios = set()
    processed_evals = set()

    if META_CSV.exists():
        df_meta = pd.read_csv(META_CSV)
        processed_scenarios = set(df_meta['scenario_id'].tolist())
    else:
        with open(META_CSV, "w") as f:
            f.write("scenario_id,repo,language,raw_loc,conf_loc,conf_chunks,total_chunks,churn_ratio,branch_imbalance,base_ccn,depth,sibling_density,fan_out,hist_res_time\n")

    if EVAL_CSV.exists():
        df_eval = pd.read_csv(EVAL_CSV)
        processed_evals = set(zip(df_eval['scenario_id'], df_eval['resolver_type']))
        print(f"[INIT] Encontradas {len(processed_evals)} avaliações anteriores em {EVAL_CSV}. Retomando...")
    else:
        with open(EVAL_CSV, "w") as f:
            f.write("scenario_id,resolver_type,pct_a_full,pct_b_full,pct_new_full,pct_a_conf,pct_b_conf,pct_new_conf,ccn_delta,exact_match,string_sim,syntax_valid,ast_equiv,ast_sim,tests_passed,tests_failed,tests_total,test_pass_rate,failure_mode,test_latency,res_strategy,diff_ratio,llm_score,conf_layer,ast_loc,fine_pat,arch_coh,arch_coupl,layer_adh\n")

    for root, _, files in os.walk(DATASET_DIR):
        base_o = next((f for f in files if f == "O" or f.startswith("O.")), None)
        if not base_o:
            continue
        ext = Path(base_o).suffix if "." in base_o else ""

        has_a = any(f == "A" or f.startswith("A.") for f in files)
        has_b = any(f == "B" or f.startswith("B.") for f in files)
        has_m = any(f == "M" or f.startswith("M.") for f in files)
        if not (has_a and has_b and has_m):
            continue

        has_ai = any("AI_M_" in f for f in files)
        if not has_ai:
            continue

        safe_name = Path(root).name
        parent_folder = Path(root).parent.name

        # --- FILTRO ANTECIPADO: PULA ARQUIVOS DE TESTE, CONFIGURAÇÃO, STUBS E DOCS ---
        candidate_rel_path = safe_name.replace("_", "/")
        if is_test_or_config_file(candidate_rel_path):
            continue

        if "_" in parent_folder:
            repo_name, merge_hash = parent_folder.rsplit("_", 1)
        elif "-" in safe_name and re.search(r"[0-9a-fA-F]{7,40}", safe_name):
            parts = safe_name.split("-")
            repo_name = parts[0]
            merge_hash = parts[-1]
        else:
            repo_name = parent_folder
            merge_hash = "HEAD"

        scenario_id = f"{parent_folder}/{safe_name}"

        matched_repo_key = None
        for k in REPO_CONFIGS:
            if k.lower() == repo_name.lower() or k.lower() == repo_name.replace("-", "").lower():
                matched_repo_key = k
                break

        if not matched_repo_key:
            continue

        repo_dir = f"./{matched_repo_key}"
        if not os.path.exists(repo_dir):
            repo_dir = f"./{repo_name}"
            if not os.path.exists(repo_dir):
                print(f"[{repo_name}] Diretório do repositório local não encontrado ({repo_dir}). Pulando.")
                continue

        def rdf(name):
            p = os.path.join(root, name)
            if not os.path.exists(p):
                p_alt = os.path.join(root, f"{name}{ext}")
                if os.path.exists(p_alt):
                    return open(p_alt, "r", encoding="utf-8", errors="ignore").read()
                return ""
            return open(p, "r", encoding="utf-8", errors="ignore").read()

        O = rdf(f"O{ext}") or rdf("O")
        A = rdf(f"A{ext}") or rdf("A")
        B = rdf(f"B{ext}") or rdf("B")
        M = rdf(f"M{ext}") or rdf("M")

        # Checkout limpo do commit de merge
        run_cmd("git reset --hard", repo_dir)
        if merge_hash != "HEAD":
            run_cmd(f"git checkout -f {merge_hash}", repo_dir)

        _, ls_tree = run_cmd("git ls-tree -r HEAD --name-only", repo_dir)
        repo_file_path = None
        for path in ls_tree.splitlines():
            if path.replace("/", "_") == safe_name:
                repo_file_path = path
                break
        if not repo_file_path:
            repo_file_path = safe_name.replace("_", "/")

        # --- FILTRO DEFINITIVO ---
        if is_test_or_config_file(repo_file_path):
            print(f"[{matched_repo_key}] Pulando arquivo de teste/config/doc: {repo_file_path}")
            continue

        print(f"\n>>> PROCESSANDO CÓDIGO DE PRODUÇÃO: {scenario_id} [{repo_file_path}]")

        abs_repo_file = os.path.join(repo_dir, repo_file_path)

        # -------------------------------------------------------------
        # 1. METADADOS DO CENÁRIO
        # -------------------------------------------------------------
        if scenario_id not in processed_scenarios:
            tmp_a, tmp_o, tmp_b = "/tmp/A", "/tmp/O", "/tmp/B"
            with open(tmp_a, "w") as f: f.write(A)
            with open(tmp_o, "w") as f: f.write(O)
            with open(tmp_b, "w") as f: f.write(B)

            run_cmd(f"git merge-file -p {tmp_a} {tmp_o} {tmp_b} > /tmp/conf", ".")
            conf_file = open("/tmp/conf", "r", errors="ignore").read()

            raw_loc = len(O.splitlines())
            in_conflict = False
            conf_loc = 0
            conf_chunks = 0

            for line in conf_file.splitlines():
                if line.startswith("<<<<<<<"):
                    in_conflict = True
                    conf_chunks += 1
                elif line.startswith(">>>>>>>"):
                    in_conflict = False
                elif in_conflict and not line.startswith("======="):
                    conf_loc += 1

            diff_lines = list(difflib.unified_diff(O.splitlines(), M.splitlines()))
            total_chunks = sum(1 for L in diff_lines if L.startswith("@@"))
            churn_ratio = round(len([L for L in diff_lines if L.startswith(("+", "-")) and not L.startswith(("+++", "---"))]) / max(raw_loc, 1), 3)

            diff_A = list(difflib.unified_diff(O.splitlines(), A.splitlines()))
            diff_B = list(difflib.unified_diff(O.splitlines(), B.splitlines()))
            loc_A = sum(1 for L in diff_A if L.startswith("+") and not L.startswith("+++"))
            loc_B = sum(1 for L in diff_B if L.startswith("+") and not L.startswith("+++"))
            branch_imb = round(abs(loc_A - loc_B) / max(loc_A + loc_B, 1), 3)

            try:
                base_ccn = lizard.analyze_file.analyze_source_code(f"tmp{ext}", O).CCN
            except Exception:
                base_ccn = 1

            depth = len(repo_file_path.split("/"))
            parent_dir = os.path.join(repo_dir, os.path.dirname(repo_file_path))
            sib_dens = len(os.listdir(parent_dir)) if os.path.exists(parent_dir) else 0
            fan_out = sum(1 for L in O.splitlines() if L.strip().startswith(("import ", "require(", "include ", "from ")))

            hist_res = get_historical_resolution_time(repo_dir, merge_hash)

            meta_row = f"{scenario_id},{matched_repo_key},{ext},{raw_loc},{conf_loc},{conf_chunks},{total_chunks},{churn_ratio},{branch_imb},{base_ccn},{depth},{sib_dens},{fan_out},{hist_res}\n"
            with open(META_CSV, "a") as f: f.write(meta_row)
            processed_scenarios.add(scenario_id)

        # -------------------------------------------------------------
        # 2. AVALIAÇÕES E EXECUÇÃO DE TESTES
        # -------------------------------------------------------------
        cfg = REPO_CONFIGS[matched_repo_key]

        # Suporte a Monorepo: instala dependências no subpacote se aplicável
        subpkg = find_subpackage_dir(repo_dir, repo_file_path)
        if subpkg:
            subpkg_key = f"{matched_repo_key}_{subpkg}"
            if subpkg_key not in INSTALLED_REPOS:
                subpkg_dir = os.path.join(repo_dir, subpkg)
                print(f"[{matched_repo_key}] Instalando dependências do subpacote: {subpkg}")
                run_cmd(NPM_INSTALL_CMD, subpkg_dir, timeout=60)
                INSTALLED_REPOS.add(subpkg_key)
        else:
            if matched_repo_key not in INSTALLED_REPOS and cfg.get("install"):
                has_root_pkg = os.path.isfile(os.path.join(repo_dir, "package.json"))
                if ("npm" in cfg["install"] or "yarn" in cfg["install"]) and not has_root_pkg:
                    pass
                else:
                    print(f"[{matched_repo_key}] Executando instalação única: {cfg['install']}")
                    ok, inst_log = run_cmd(cfg["install"], repo_dir, timeout=60)
                    if not ok:
                        print(f"  [WARN] Aviso durante instalação em {matched_repo_key}:\n{inst_log[-300:]}")
                INSTALLED_REPOS.add(matched_repo_key)

        targets = {
            "Human_M": M,
            "AI_light": rdf(f"AI_M_light{ext}") or rdf("AI_M_light"),
            "AI_medium": rdf(f"AI_M_medium{ext}") or rdf("AI_M_medium"),
            "AI_advanced": rdf(f"AI_M_advanced{ext}") or rdf("AI_M_advanced"),
        }

        diff_snippet = "\n".join(list(difflib.unified_diff(A.splitlines(), B.splitlines()))[:100])

        # Flag de controle: se o teste do Humano falhar, não executamos testes para as IAs
        human_test_succeeded = False

        # Avalia sempre o Humano primeiro para validar a sanidade do ambiente de testes
        resolvers_order = ["Human_M", "AI_light", "AI_medium", "AI_advanced"]

        for resolver in resolvers_order:
            target_code = targets.get(resolver)
            if not target_code or (scenario_id, resolver) in processed_evals:
                continue

            t_lines = normalize_lines(target_code)
            a_lines, b_lines = normalize_lines(A), normalize_lines(B)
            pa_f, pb_f, pn_f = get_line_provenance(t_lines, a_lines, b_lines)

            try:
                t_ccn = lizard.analyze_file.analyze_source_code(f"tmp{ext}", target_code).CCN
            except Exception:
                t_ccn = base_ccn

            try:
                base_ccn = lizard.analyze_file.analyze_source_code(f"tmp{ext}", O).CCN
            except Exception:
                base_ccn = 1

            ccn_delta = t_ccn - base_ccn

            exact = 1 if target_code.strip() == M.strip() else 0
            str_sim = round(difflib.SequenceMatcher(None, M, target_code).ratio(), 3)
            syn_valid, ast_eq, ast_sim = get_ast_metrics(M, target_code, ext)

            if resolver == "Human_M":
                syn_valid = True

            if pn_f > 0.2: strategy = "Adapted"
            elif pa_f > 0.85: strategy = "Select-A"
            elif pb_f > 0.85: strategy = "Select-B"
            else: strategy = "Concat"

            diff_ratio = round(pn_f, 3)

            # Injeta a resolução no arquivo de código de produção
            os.makedirs(os.path.dirname(abs_repo_file), exist_ok=True)
            with open(abs_repo_file, "w", encoding="utf-8") as f:
                f.write(target_code)

            # Obtém comando de teste direcionado
            test_cwd, test_cmd = get_targeted_test_command(repo_dir, repo_file_path, cfg["test"], ext)

            t_pass, t_fail, t_total = 0, 0, 0
            latency = 0.0
            log = ""

            # REGRA DE OURO: Só roda testes para a IA se o teste humano PASSOU (ou se estivermos avaliando o humano agora)
            should_run_test = (resolver == "Human_M") or human_test_succeeded

            if should_run_test and test_cmd:
                start_t = time.time()
                passed, log = run_cmd(test_cmd, test_cwd, timeout=60)
                latency = round(time.time() - start_t, 2)
                t_pass, t_fail, t_total = parse_test_summary(log)

                # Fallback direto caso o runner configurado não tenha capturado
                if t_total == 0:
                    if ext == ".rb":
                        test_file = find_ruby_test_file(repo_dir, repo_file_path) or repo_file_path
                        fallback_cmd = f"rspec {test_file}" if ("rspec" in cfg["test"] or test_file.endswith("_spec.rb")) else f"ruby -Ilib -Itest {test_file}"
                        passed_fb, log_fb = run_cmd(fallback_cmd, repo_dir, timeout=60)
                        fb_pass, fb_fail, fb_total = parse_test_summary(log_fb)
                        if fb_total > 0:
                            test_cmd, log = fallback_cmd, log_fb
                            t_pass, t_fail, t_total = fb_pass, fb_fail, fb_total
                    elif ext in [".py", ".pyi"]:
                        t_file = find_python_test_file(repo_dir, repo_file_path)
                        if t_file:
                            fallback_cmd = f"PYTHONPATH=src:.:$PYTHONPATH {sys.executable} -m pytest -q --assert=plain {t_file}"
                            passed_fb, log_fb = run_cmd(fallback_cmd, repo_dir, timeout=60)
                            fb_pass, fb_fail, fb_total = parse_test_summary(log_fb)
                            if fb_total > 0:
                                test_cmd, log = fallback_cmd, log_fb
                                t_pass, t_fail, t_total = fb_pass, fb_fail, fb_total
            elif not should_run_test:
                log = "[IGNORADO] Teste da IA ignorado pois o teste da resolução humana falhou/quebrou neste cenário."
            else:
                log = "[DIAGNOSTIC] Nenhum teste direcionado encontrado para este arquivo de produção."

            # Valida se o Humano teve sucesso pleno para permitir testes das IAs a seguir
            if resolver == "Human_M":
                if t_total > 0 and t_fail == 0:
                    human_test_succeeded = True
                else:
                    human_test_succeeded = False
                    print(f"  [CONTROLE REPROVADO] Humano falhou ou teve 0 testes ({t_pass}/{t_total}). Execuções de teste das IAs serão ignoradas.")

            pass_rate = round(t_pass / max(t_total, 1), 3)

            if t_fail == 0 and t_total > 0:
                fail_mode = 0
            elif "TIMEOUT" in log:
                fail_mode = 4
            elif not should_run_test:
                fail_mode = 5  # Falha herdada do baseline humano (ambiente inválido)
            elif t_total == 0:
                fail_mode = 2  # Erro de compilação / importação / sem teste
                if test_cmd and should_run_test:
                    print(f"    [DIAGNOSTIC] Comando: {test_cmd}")
                    err_lines = [l for l in log.splitlines() if any(w in l for w in ["[ERROR]", "FAIL", "Error", "failed", "TypeError", "ModuleNotFoundError", "ImportError"])]
                    print(f"    [DIAGNOSTIC] Saída: {err_lines[:5] if err_lines else log.strip()[-300:]}")
            else:
                fail_mode = 3  # Falha de asserção lógica

            # Restaura o repositório
            if merge_hash != "HEAD":
                run_cmd(f"git checkout {merge_hash} -- {repo_file_path}", repo_dir)
            else:
                run_cmd(f"git checkout HEAD -- {repo_file_path}", repo_dir)

            llm_res = ask_llm_metrics(diff_snippet, target_code)

            row = (
                f"{scenario_id},{matched_repo_key},{ext},{resolver},{pa_f},{pb_f},{pn_f},0,0,0,{ccn_delta},"
                f"{exact},{str_sim},{int(syn_valid)},{ast_eq},{ast_sim},{t_pass},{t_fail},{t_total},"
                f"{pass_rate},{fail_mode},{latency},{strategy},{diff_ratio},"
                f"{llm_res.get('llm_judge_score',0)},{llm_res.get('conflict_layer',3)},"
                f"{llm_res.get('ast_location','Unknown')},{llm_res.get('fine_pattern','Unknown')},"
                f"{llm_res.get('arch_cohesion',0)},{llm_res.get('arch_coupling',0)},{llm_res.get('layer_adherence',0)}\n"
            )

            with open(EVAL_CSV, "a") as f:
                f.write(row)
            processed_evals.add((scenario_id, resolver))

            status_str = f"Testes:{t_pass}/{t_total} (Falhas:{t_fail})" if should_run_test else "[TESTES DA IA PULADOS]"
            print(f"  [{resolver[:5]}] Match:{exact} Sim:{str_sim} Syn:{int(syn_valid)} {status_str} Lat:{latency}s New%:{pn_f}")

if __name__ == "__main__":
    main()