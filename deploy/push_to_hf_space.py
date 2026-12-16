"""Publish Guardian to a public Hugging Face Space (Docker), from the repository root. Works on Windows, Mac and Linux.

  py -m pip install huggingface_hub
  py deploy/push_to_hf_space.py <hf-username>/guardian

Needs a Hugging Face token with write access: set HF_TOKEN, or run `huggingface-cli login` once, or paste it when
asked. If DELTA_TESTNET_KEY and DELTA_TESTNET_SECRET are set in this shell, they are stored as Space secrets (never
printed or uploaded as files). The Space builds the Dockerfile and serves the app at
https://<hf-username>-guardian.hf.space after a few minutes.

  py deploy/push_to_hf_space.py <hf-username>/guardian --dry-run      lists the files without uploading
"""
import getpass
import os
import pathlib
import sys

ROOT = pathlib.Path(__file__).resolve().parent.parent
MODEL_FILES = ["impact_p10.txt", "impact_p50.txt", "impact_p90.txt", "impact_metrics.json", "real_herds.json",
               "router.json"]


def files():
    """(path in the Space, local path): exactly what the Dockerfile copies, plus the Space's README."""
    out = [("Dockerfile", ROOT / "Dockerfile"), (".dockerignore", ROOT / ".dockerignore"),
           ("README.md", ROOT / "deploy" / "huggingface" / "README.md")]
    for p in sorted((ROOT / "guardian").rglob("*")):
        if p.is_file() and "__pycache__" not in p.parts and p.suffix != ".pyc":
            out.append((p.relative_to(ROOT).as_posix(), p))
    out += [(f"proto/out/{name}", ROOT / "proto" / "out" / name) for name in MODEL_FILES]
    missing = [str(local) for _, local in out if not local.exists()]
    if missing:
        raise SystemExit("missing files: " + ", ".join(missing))
    return out


def main():
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    if len(args) != 1 or "/" not in args[0]:
        raise SystemExit(__doc__)
    repo_id, dry = args[0], "--dry-run" in sys.argv
    todo = files()
    if dry:
        for remote, local in todo:
            print(f"{remote}  <-  {local} ({local.stat().st_size:,} bytes)")
        print(f"{len(todo)} files would go to https://huggingface.co/spaces/{repo_id}")
        return
    from huggingface_hub import CommitOperationAdd, HfApi
    from huggingface_hub.utils import get_token

    token = os.environ.get("HF_TOKEN") or get_token() or getpass.getpass("Hugging Face write token: ").strip()
    api = HfApi(token=token)
    api.create_repo(repo_id, repo_type="space", space_sdk="docker", private=False, exist_ok=True)
    api.create_commit(repo_id, repo_type="space", commit_message="Deploy Guardian",
                      operations=[CommitOperationAdd(path_in_repo=r, path_or_fileobj=str(p)) for r, p in todo])
    for name in ("DELTA_TESTNET_KEY", "DELTA_TESTNET_SECRET"):
        if os.environ.get(name):
            api.add_space_secret(repo_id, name, os.environ[name])
            print(f"Space secret {name} set")
    user, space = repo_id.split("/")
    print(f"Uploaded {len(todo)} files. Build log: https://huggingface.co/spaces/{repo_id}")
    print(f"App (after the build, a few minutes): https://{user.lower()}-{space.lower().replace('_', '-')}.hf.space")


if __name__ == "__main__":
    main()
