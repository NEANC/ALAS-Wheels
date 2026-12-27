"""按验证运行 ID 收集离线依赖。只下载和校验，不修改 GitHub 发布。"""
import csv
import hashlib
import json
import subprocess
import sys
import zipfile
from pathlib import Path

from wheelhouse import inputs, requirements, unpacked

REPO = "NEANC/ALAS-Wheels"


def pack(folder, platform, log):
    """校对报告、输入来源、产物和体积，只收录本平台安装所需文件。"""
    specs = inputs(platform)
    pins = requirements(folder, specs)
    lines = [line.split("ALAS-SIZE ", 1)[1] for line in log.splitlines() if "ALAS-SIZE " in line]
    # 打包单元测试也会输出一个样例报告，使用最后一次完整构建的数据。
    start = max(i for i, line in enumerate(lines) if line.startswith("package,input,wheel,"))
    report = "\n".join(lines[start:]) + "\n"
    rows = list(csv.DictReader(lines[start:]))
    if len(rows) != len(specs) or {r["package"] for r in rows} != specs.keys():
        raise ValueError("Incomplete size report")
    files = {p.name: p for p in folder.glob("*.whl")}
    if {r["wheel"] for r in rows} != files.keys():
        raise ValueError("Unexpected artifacts")
    for row in rows:
        spec = specs[row["package"]]
        wheel = files[row["wheel"]]
        if (row["input"] != spec["url"].split("/")[-1] or
                wheel.stat().st_size != int(row["zip_after"]) or unpacked(wheel) != int(row["bytes_after"])):
            raise ValueError("Artifact mismatch: " + wheel.name)
        if row["input"] == wheel.name and hashlib.sha256(wheel.read_bytes()).hexdigest() != spec["sha256"]:
            raise ValueError("Core wheel changed: " + wheel.name)
    output = folder / f"ALAS-cp312-{platform}.zip"
    with zipfile.ZipFile(output, "w") as z:
        for path in sorted(files.values()):
            z.write(path, path.name)
        z.writestr("requirements.txt", pins)
        z.writestr("sizes.csv", report)
    return output


def collect(run_id):
    """限定为本仓库手动触发且通过的单平台验证运行。"""
    if not run_id.isdigit():
        raise ValueError(run_id)
    api = f"repos/{REPO}/actions/runs/{run_id}"
    run = json.loads(subprocess.check_output(["gh", "api", api]))
    platform = run["display_title"].split()[-1]
    if (run["path"] != ".github/workflows/package.yml" or run["event"] != "workflow_dispatch" or
            run["head_repository"]["full_name"] != REPO or run["conclusion"] != "success" or
            run["display_title"] != f"CPython 3.12 · {platform}"):
        raise ValueError("Expected a successful CPython 3.12 platform run")
    inputs(platform)
    folder = Path("dist") / run_id
    log = subprocess.check_output(["gh", "run", "view", run_id, "-R", REPO, "--log"]).decode("utf8")
    subprocess.run(["gh", "run", "download", run_id, "-R", REPO, "-n", "wheels-" + platform,
                    "-D", str(folder)], check=True)
    output = pack(folder, platform, log)
    print(hashlib.sha256(output.read_bytes()).hexdigest(), output)


if __name__ == "__main__":
    collect(sys.argv[1])
