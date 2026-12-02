import os
import re
import shutil
import subprocess
import time

ONLY_MODELS = ""
BRANCH = "main"
REPO = "github.com/amareshhebbar/FaultLine"
BASE = "/content"
CODE = f"{BASE}/FaultLine/models"
WORK = f"{BASE}/faultline_models_dry"
LOG = f"{BASE}/faultline_dry.log"
CONFIG = "configs/config_dry.yaml"


def secret(key):
    try:
        from google.colab import userdata

        return userdata.get(key) or ""
    except Exception:
        return os.environ.get(key, "")


os.environ["HF_TOKEN"] = secret("HF_TOKEN")
GH_TOKEN = secret("GH_TOKEN")
os.environ["HF_HUB_DISABLE_XET"] = "1"
os.environ["UPLOAD_LOGS"] = "1"
os.environ["CLEAN_WORK"] = "0"
os.environ["PYTORCH_CUDA_ALLOC_CONF"] = "expandable_segments:True"
os.environ["FLM_CONFIG"] = CONFIG
os.environ["FLM_WORK"] = WORK
os.environ["ONLY_MODELS"] = ONLY_MODELS
os.environ["INSTALL_VLLM"] = "0"

if not os.environ["HF_TOKEN"]:
    raise SystemExit("add HF_TOKEN in Colab secrets (write access) and turn on notebook access")

skip = re.compile(r"(\d+%\|)|(it/s\])|(s/it\])|(examples/s)|(^INFO )|(^\s*$)")


def sh(cmd):
    r = subprocess.run(cmd, shell=True, capture_output=True, text=True, executable="/bin/bash")
    return (r.stdout + r.stderr).strip()


def stream(cmd, cwd=None, env=None):
    tail = []
    with open(LOG, "a") as lf:
        lf.write(f"\n######## {cmd} {time.strftime('%H:%M:%S')}\n")
        p = subprocess.Popen(cmd, shell=True, cwd=cwd, env=env or os.environ.copy(), stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, bufsize=1, executable="/bin/bash")
        for raw in p.stdout:
            lf.write(raw)
            for line in re.split(r"\r", raw.rstrip("\n")):
                if line and not skip.search(line):
                    print(line[:220], flush=True)
                    tail.append(line)
                    tail[:] = tail[-200:]
        rc = p.wait()
    return rc, tail


print(sh("nvidia-smi --query-gpu=name,memory.total,compute_cap,driver_version --format=csv,noheader") or "NO GPU, set Runtime to T4 GPU")
print(sh(f"df -h {BASE} | tail -n 1"))
driver = sh("nvidia-smi --query-gpu=driver_version --format=csv,noheader").split(".")[0]
driver = int(driver) if driver.isdigit() else 0
if not driver:
    raise SystemExit("no GPU driver found, set Runtime to T4 GPU")

url = f"https://{GH_TOKEN}@{REPO}" if GH_TOKEN else f"https://{REPO}"
if os.path.isdir(f"{BASE}/FaultLine/.git"):
    print(sh(f"git -C {BASE}/FaultLine fetch -q origin && git -C {BASE}/FaultLine checkout -q {BRANCH} && git -C {BASE}/FaultLine pull -q"))
else:
    print(sh(f"git clone -q -b {BRANCH} {url} {BASE}/FaultLine"))
print(sh(f"git -C {BASE}/FaultLine log --oneline -1"))
if not os.path.isdir(CODE):
    raise SystemExit(f"clone failed, {CODE} not found")

if driver >= 580:
    tries = [("", "2.14.0"), ("https://download.pytorch.org/whl/cu128", "2.14.0"), ("https://download.pytorch.org/whl/cu126", "")]
elif driver >= 570:
    tries = [("https://download.pytorch.org/whl/cu128", "2.14.0"), ("https://download.pytorch.org/whl/cu128", ""), ("https://download.pytorch.org/whl/cu126", "")]
else:
    tries = [("https://download.pytorch.org/whl/cu126", "2.14.0"), ("https://download.pytorch.org/whl/cu126", ""), ("https://download.pytorch.org/whl/cu124", "")]

check_torch = ".venv/bin/python -c \"import torch; assert torch.cuda.is_available(); print('torch', torch.__version__, 'cuda', torch.version.cuda, torch.cuda.get_device_name())\""
ready = sh(f"cd {CODE} && {check_torch}").startswith("torch")
for index, version in ([] if ready else tries):
    print(f"setup with torch {version or 'latest'} from {index or 'pypi'}")
    shutil.rmtree(f"{CODE}/.venv", ignore_errors=True)
    env = os.environ.copy()
    env["TORCH_INDEX"] = index
    env["TORCH_VERSION"] = version
    rc, _ = stream("bash setup.sh", cwd=CODE, env=env)
    out = sh(f"cd {CODE} && {check_torch}")
    print(out.splitlines()[-1] if out else "torch check gave no output")
    if rc == 0 and out.startswith("torch"):
        ready = True
        break
if not ready:
    raise SystemExit("could not install a torch that sees the GPU, send me the log at " + LOG)

stream(".venv/bin/python run.py diffcheck", cwd=CODE)
rc, tail = stream(".venv/bin/python run.py pipeline", cwd=CODE)
print()
print(sh(f"cd {CODE} && .venv/bin/python run.py status"))
print()
if rc == 0 and any("pipeline complete" in t for t in tail):
    print("DRY OK: every step ran on Colab. Now start the pod with scripts/start_cell.py and MODE = \"small\".")
else:
    stopped = next((t for t in reversed(tail) if "STOPPED at" in t), "STOPPED at unknown step")
    print("DRY FAILED", stopped.split("STOPPED", 1)[-1].strip())
    print("full log:", LOG)
    print("fix it, then run this cell again. Finished steps are skipped.")
