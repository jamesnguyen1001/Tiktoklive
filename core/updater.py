"""Auto-updater and portable ZIP packager for TikTok LIVE Studio Auto-Restart Tool.

Zero third-party dependencies (Python 3 stdlib only).
"""

from __future__ import annotations

import argparse
import hashlib
import io
import json
import os
import posixpath
import re
import shutil
import ssl
import subprocess
import sys
import tempfile
import urllib.error
import urllib.request
import zipfile
from pathlib import Path
from typing import Any

DEFAULT_VERSION = "2.3.0"
DEFAULT_BRANCH = "main"

ALLOWED_ROOT_FILES = frozenset(
    {
        "tiktok_auto_restart.py",
        "Chay_Tool_Auto_Restart.bat",
        "HUONG_DAN_SU_DUNG.md",
        "version.json",
    }
)

REQUIRED_ARCHIVE_FILES = (
    "tiktok_auto_restart.py",
    "core/manager_core.py",
    "hook/auto_restart_hook.js",
)

USER_AGENT = "TikTokLiveAutoRestart-Updater/2.3"


def parse_semver(version: str) -> tuple[int, ...]:
    """Parse a semantic version string such as 'v2.3.1' into an int tuple."""
    cleaned = str(version or "").strip()
    if cleaned.lower().startswith("v"):
        cleaned = cleaned[1:]
    parts = re.findall(r"\d+", cleaned)
    if not parts:
        return (0,)
    return tuple(int(p) for p in parts)


def is_newer_version(remote_v: str, local_v: str) -> bool:
    """Return True if remote_v is strictly newer than local_v."""
    r_parts = list(parse_semver(remote_v))
    l_parts = list(parse_semver(local_v))
    max_len = max(len(r_parts), len(l_parts))
    r_parts.extend([0] * (max_len - len(r_parts)))
    l_parts.extend([0] * (max_len - len(l_parts)))
    return tuple(r_parts) > tuple(l_parts)


def bump_patch_version(version: str) -> str:
    """Increment the patch component of a SemVer string (e.g. '2.3.0' -> '2.3.1')."""
    cleaned = str(version or "").strip()
    if cleaned.lower().startswith("v"):
        cleaned = cleaned[1:]
    parts = [int(p) for p in re.findall(r"\d+", cleaned)]
    if not parts:
        return "1.0.1"
    while len(parts) < 3:
        parts.append(0)
    return f"{parts[0]}.{parts[1]}.{parts[2] + 1}"


def is_git_repo_dir(base_dir: Path) -> bool:
    """Return True when base_dir is a developer Git working tree (has .git)."""
    return (Path(base_dir) / ".git").exists()


def _run_git(cwd: Path, args: list[str], timeout: int = 45) -> subprocess.CompletedProcess:
    creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0) if os.name == "nt" else 0
    return subprocess.run(
        ["git", *args],
        cwd=str(cwd),
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=timeout,
        creationflags=creationflags,
    )


def publish_update_to_github(
    base_dir: Path,
    new_version: str,
    changelog: str = "",
    rebuild_zip: bool = True,
) -> dict[str, Any]:
    """Bump version.json, commit all changes, push to GitHub, and optionally rebuild portable ZIP.

    Intended strictly for the tool maintainer's Git workspace.
    """
    root = Path(base_dir).resolve()
    if not is_git_repo_dir(root):
        return {
            "success": False,
            "error": "Thư mục này không phải kho Git (.git). Chỉ máy chủ phát triển mới đẩy update lên GitHub được.",
        }

    local = read_local_version(root)
    old_ver = local["version"]
    branch = local.get("branch") or DEFAULT_BRANCH
    repo = local.get("github_repo") or ""

    clean_ver = str(new_version or "").strip()
    if clean_ver.lower().startswith("v"):
        clean_ver = clean_ver[1:]
    if not re.match(r"^\d+\.\d+\.\d+$", clean_ver):
        return {
            "success": False,
            "error": f"Số phiên bản '{new_version}' không hợp lệ. Hãy nhập theo dạng X.Y.Z (ví dụ: {bump_patch_version(old_ver)}).",
        }
    if not is_newer_version(clean_ver, old_ver):
        return {
            "success": False,
            "error": f"Phiên bản mới (v{clean_ver}) phải lớn hơn phiên bản hiện tại (v{old_ver}) để máy bạn bè tự nhận Update.",
        }

    clean_changelog = str(changelog or "").strip() or f"Cập nhật phiên bản v{clean_ver}."
    manifest_path = root / "version.json"
    old_manifest_bytes = manifest_path.read_bytes() if manifest_path.exists() else None

    new_manifest = {
        "version": clean_ver,
        "github_repo": repo,
        "branch": branch,
        "changelog": clean_changelog,
    }
    manifest_path.write_text(json.dumps(new_manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    try:
        r_add = _run_git(root, ["add", "-A"], timeout=20)
        if r_add.returncode != 0:
            raise RuntimeError(f"git add thất bại: {(r_add.stderr or r_add.stdout).strip()}")

        short_msg = clean_changelog.splitlines()[0][:80]
        commit_msg = f"Release v{clean_ver}: {short_msg}"
        r_commit = _run_git(root, ["commit", "-m", commit_msg], timeout=30)
        if r_commit.returncode != 0:
            raise RuntimeError(f"git commit thất bại: {(r_commit.stderr or r_commit.stdout).strip()}")
    except Exception as exc:
        if old_manifest_bytes is not None:
            manifest_path.write_bytes(old_manifest_bytes)
        return {"success": False, "error": str(exc)}

    r_hash = _run_git(root, ["rev-parse", "--short", "HEAD"], timeout=10)
    commit_hash = (r_hash.stdout or "").strip()

    try:
        r_push = _run_git(root, ["push", "origin", branch], timeout=60)
        if r_push.returncode != 0:
            detail = (r_push.stderr or r_push.stdout or "").strip()
            return {
                "success": False,
                "committed_locally": True,
                "commit_hash": commit_hash,
                "error": f"Đã commit cục bộ ({commit_hash}) nhưng git push thất bại:\n{detail}",
            }
    except Exception as exc:
        return {
            "success": False,
            "committed_locally": True,
            "commit_hash": commit_hash,
            "error": f"Lỗi khi đẩy lên GitHub (git push): {exc}",
        }

    zip_path = ""
    if rebuild_zip:
        pkg = build_portable_package(root, root / "dist")
        if pkg.get("success"):
            zip_path = str(pkg.get("zip_path") or "")

    return {
        "success": True,
        "old_version": old_ver,
        "new_version": clean_ver,
        "branch": branch,
        "github_repo": repo,
        "commit_hash": commit_hash,
        "zip_path": zip_path,
        "error": "",
    }


def normalize_github_repo(raw: str) -> str:
    """Normalize 'https://github.com/user/repo.git' or 'user/repo/' -> 'user/repo'."""
    s = str(raw or "").strip()
    if not s:
        return ""
    s = re.sub(r"^https?://(?:www\.)?github\.com/", "", s, flags=re.IGNORECASE)
    s = s.strip("/")
    if s.lower().endswith(".git"):
        s = s[:-4]
    parts = [p for p in s.split("/") if p]
    if len(parts) < 2:
        return ""
    return f"{parts[0]}/{parts[1]}"


def build_github_urls(github_repo: str, branch: str = DEFAULT_BRANCH) -> dict[str, str]:
    """Build raw manifest URL and branch archive ZIP URL for a GitHub repo."""
    repo = normalize_github_repo(github_repo)
    br = str(branch or DEFAULT_BRANCH).strip() or DEFAULT_BRANCH
    if not repo:
        return {"manifest_url": "", "zip_url": "", "repo": "", "branch": br}
    return {
        "repo": repo,
        "branch": br,
        "manifest_url": f"https://raw.githubusercontent.com/{repo}/{br}/version.json",
        "zip_url": f"https://github.com/{repo}/archive/refs/heads/{br}.zip",
    }


def read_local_version(base_dir: Path) -> dict[str, Any]:
    """Read local version.json safely, falling back to sane defaults."""
    info: dict[str, Any] = {
        "version": DEFAULT_VERSION,
        "github_repo": "",
        "branch": DEFAULT_BRANCH,
        "changelog": "",
    }
    manifest_path = Path(base_dir) / "version.json"
    if not manifest_path.exists():
        return info
    try:
        raw = json.loads(manifest_path.read_text(encoding="utf-8"))
        if isinstance(raw, dict):
            if raw.get("version"):
                info["version"] = str(raw["version"]).strip()
            if "github_repo" in raw:
                info["github_repo"] = normalize_github_repo(str(raw.get("github_repo") or ""))
            if raw.get("branch"):
                info["branch"] = str(raw["branch"]).strip() or DEFAULT_BRANCH
            if "changelog" in raw:
                info["changelog"] = str(raw.get("changelog") or "")
    except Exception:
        pass
    return info


def _is_ssl_cert_error(exc: BaseException) -> bool:
    """Detect Python OpenSSL missing-issuer cert errors common on fresh Windows VMs."""
    if isinstance(exc, ssl.SSLCertVerificationError):
        return True
    reason = getattr(exc, "reason", None)
    if isinstance(reason, ssl.SSLCertVerificationError):
        return True
    msg = f"{exc} {reason or ''}"
    return "CERTIFICATE_VERIFY_FAILED" in msg or "unable to get local issuer certificate" in msg.lower()


def _fetch_bytes_windows_native(url: str, timeout: int = 15) -> bytes:
    """Fetch HTTPS content via Windows native SChannel (curl.exe / .NET WebClient).

    Unlike Python's OpenSSL on fresh Windows VMs, SChannel performs full TLS certificate
    verification AND triggers Windows Automatic Root Certificate Update automatically.
    """
    creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0) if os.name == "nt" else 0
    # 1. Try built-in Windows curl.exe (uses SChannel on Windows 10 1803+ / Windows 11)
    curl_exe = shutil.which("curl.exe") or shutil.which("curl")
    if curl_exe:
        res = subprocess.run(
            [
                curl_exe,
                "-fsSL",
                "--max-time",
                str(max(5, int(timeout))),
                "-H",
                f"User-Agent: {USER_AGENT}",
                "-H",
                "Cache-Control: no-cache",
                url,
            ],
            capture_output=True,
            timeout=max(10, int(timeout) + 5),
            creationflags=creationflags,
        )
        if res.returncode == 0 and res.stdout:
            return res.stdout

    # 2. Fallback to PowerShell .NET WebClient (also uses SChannel with full TLS verification)
    fd, tmp_name = tempfile.mkstemp(prefix="tt_upd_", suffix=".bin")
    os.close(fd)
    tmp_path = Path(tmp_name)
    try:
        safe_url = url.replace("'", "''")
        safe_out = str(tmp_path).replace("'", "''")
        ps_cmd = (
            "[Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12; "
            "$wc = New-Object Net.WebClient; "
            f"$wc.Headers.Add('User-Agent', '{USER_AGENT}'); "
            f"$wc.DownloadFile('{safe_url}', '{safe_out}')"
        )
        res_ps = subprocess.run(
            ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command", ps_cmd],
            capture_output=True,
            text=True,
            timeout=max(15, int(timeout) + 10),
            creationflags=creationflags,
        )
        if res_ps.returncode == 0 and tmp_path.exists() and tmp_path.stat().st_size > 0:
            return tmp_path.read_bytes()
        detail = (res_ps.stderr or res_ps.stdout or "").strip()
        raise RuntimeError(f"Windows native HTTPS fetch failed: {detail or 'unknown error'}")
    finally:
        try:
            tmp_path.unlink(missing_ok=True)
        except OSError:
            pass


def _fetch_bytes(url: str, timeout: int = 15) -> bytes:
    req = urllib.request.Request(
        url,
        headers={
            "User-Agent": USER_AGENT,
            "Cache-Control": "no-cache",
            "Pragma": "no-cache",
        },
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return resp.read()
    except Exception as exc:
        if os.name == "nt" and url.lower().startswith("https://") and _is_ssl_cert_error(exc):
            return _fetch_bytes_windows_native(url, timeout=timeout)
        raise


def check_for_update(
    base_dir: Path,
    timeout: int = 8,
    manifest_url_override: str | None = None,
    zip_url_override: str | None = None,
) -> dict[str, Any]:
    """Check remote version.json against local version.json.

    Never raises; returns a structured status dictionary.
    """
    local = read_local_version(base_dir)
    local_ver = local["version"]
    repo = local["github_repo"]
    branch = local["branch"]

    if manifest_url_override:
        manifest_url = manifest_url_override
        zip_url = zip_url_override or ""
    else:
        if not repo:
            return {
                "status": "unconfigured",
                "update_available": False,
                "local_version": local_ver,
                "remote_version": "",
                "changelog": "",
                "zip_url": "",
                "error": "Chưa cấu hình github_repo trong version.json",
            }
        urls = build_github_urls(repo, branch)
        manifest_url = urls["manifest_url"]
        zip_url = zip_url_override or urls["zip_url"]

    try:
        raw_bytes = _fetch_bytes(manifest_url, timeout=timeout)
        remote_data = json.loads(raw_bytes.decode("utf-8"))
        if not isinstance(remote_data, dict) or not remote_data.get("version"):
            return {
                "status": "error",
                "update_available": False,
                "local_version": local_ver,
                "remote_version": "",
                "changelog": "",
                "zip_url": zip_url,
                "error": "File version.json từ server không hợp lệ.",
            }

        remote_ver = str(remote_data.get("version")).strip()
        changelog = str(remote_data.get("changelog") or "").strip()
        remote_zip_url = str(remote_data.get("zip_url") or "").strip() or zip_url
        if not remote_zip_url and remote_data.get("github_repo"):
            remote_zip_url = build_github_urls(
                str(remote_data.get("github_repo")),
                str(remote_data.get("branch") or branch),
            )["zip_url"]

        has_update = is_newer_version(remote_ver, local_ver)
        return {
            "status": "update_available" if has_update else "up_to_date",
            "update_available": has_update,
            "local_version": local_ver,
            "remote_version": remote_ver,
            "changelog": changelog,
            "zip_url": remote_zip_url,
            "error": "",
        }
    except urllib.error.HTTPError as exc:
        return {
            "status": "error",
            "update_available": False,
            "local_version": local_ver,
            "remote_version": "",
            "changelog": "",
            "zip_url": zip_url,
            "error": f"HTTP {exc.code}: Không tải được version.json ({exc.reason})",
        }
    except Exception as exc:
        return {
            "status": "error",
            "update_available": False,
            "local_version": local_ver,
            "remote_version": "",
            "changelog": "",
            "zip_url": zip_url,
            "error": f"Không thể kết nối kiểm tra cập nhật: {exc}",
        }


def _sha256_file(path: Path) -> str:
    if not path.exists() or not path.is_file():
        return ""
    h = hashlib.sha256()
    h.update(path.read_bytes())
    return h.hexdigest()


def _is_unsafe_zip_member(raw_name: str) -> bool:
    """Detect Zip-Slip / absolute / drive-qualified paths before normalization."""
    normalized_sep = raw_name.replace("\\", "/")
    if not normalized_sep or normalized_sep.startswith("/"):
        return True
    if re.match(r"^[a-zA-Z]:", normalized_sep):
        return True
    segments = [seg for seg in normalized_sep.split("/") if seg]
    if any(seg == ".." for seg in segments):
        return True
    return False


def _is_allowed_runtime_relpath(rel_posix: str) -> bool:
    """Strict whitelist of runtime files eligible for overwrite during auto-update."""
    if rel_posix in ALLOWED_ROOT_FILES:
        return True
    parts = rel_posix.split("/")
    if len(parts) == 2:
        folder, filename = parts
        if folder == "core" and filename.endswith(".py") and filename != "__pycache__":
            return True
        if folder == "hook" and filename.endswith(".js"):
            return True
    return False


def _detect_single_root_prefix(names: list[str]) -> str:
    """Return common single top-level directory prefix (e.g. 'repo-main/') if all safe files share it."""
    top_levels: set[str] = set()
    has_root_file = False
    for name in names:
        clean = name.replace("\\", "/").strip("/")
        if not clean:
            continue
        if "/" not in clean:
            # Could be a directory entry itself or a root file; check if original ended with '/'
            if name.replace("\\", "/").endswith("/"):
                top_levels.add(clean)
            else:
                has_root_file = True
        else:
            top_levels.add(clean.split("/", 1)[0])
    if not has_root_file and len(top_levels) == 1:
        return next(iter(top_levels)) + "/"
    return ""


def _atomic_write_bytes(dest: Path, data: bytes) -> None:
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = dest.with_name(dest.name + ".update_tmp")
    tmp_path.write_bytes(data)
    try:
        os.replace(tmp_path, dest)
    except PermissionError:
        # Fallback if antivirus or Windows momentarily locks replace
        dest.write_bytes(data)
        try:
            tmp_path.unlink(missing_ok=True)
        except OSError:
            pass


def apply_zip_update(zip_bytes: bytes, target_dir: Path) -> dict[str, Any]:
    """Validate and apply an update ZIP archive to target_dir safely.

    - Blocks Zip-Slip and path traversal.
    - Overwrites ONLY whitelisted runtime files (never touches %APPDATA% config).
    - Backs up overwritten files into target_dir / '.backup_prev'.
    - Reports whether hook/auto_restart_hook.js changed.
    """
    target_root = Path(target_dir).resolve()
    backup_root = target_root / ".backup_prev"

    try:
        zf = zipfile.ZipFile(io.BytesIO(zip_bytes), "r")
    except Exception as exc:
        return {"success": False, "error": f"File ZIP cập nhật bị lỗi: {exc}"}

    with zf:
        infos = zf.infolist()
        safe_names = [
            info.filename
            for info in infos
            if not info.is_dir() and not _is_unsafe_zip_member(info.filename)
        ]
        prefix = _detect_single_root_prefix(safe_names)

        staged: dict[str, bytes] = {}
        skipped_unsafe: list[str] = []

        for info in infos:
            if info.is_dir():
                continue
            raw_name = info.filename
            if _is_unsafe_zip_member(raw_name):
                skipped_unsafe.append(raw_name)
                continue

            norm_name = raw_name.replace("\\", "/")
            if prefix and norm_name.startswith(prefix):
                rel = norm_name[len(prefix) :]
            else:
                rel = norm_name

            rel = posixpath.normpath(rel)
            if rel.startswith("..") or rel.startswith("/") or rel == ".":
                skipped_unsafe.append(raw_name)
                continue

            if not _is_allowed_runtime_relpath(rel):
                continue

            dest_candidate = (target_root / rel).resolve()
            try:
                dest_candidate.relative_to(target_root)
            except ValueError:
                skipped_unsafe.append(raw_name)
                continue

            staged[rel] = zf.read(info)

    missing_required = [req for req in REQUIRED_ARCHIVE_FILES if req not in staged]
    if missing_required:
        return {
            "success": False,
            "error": f"Gói cập nhật thiếu file bắt buộc: {', '.join(missing_required)}",
            "skipped_unsafe": skipped_unsafe,
        }

    def _hook_bundle_hash(root_dir: Path) -> str:
        h = hashlib.sha256()
        hd = root_dir / "hook"
        if hd.is_dir():
            for fp in sorted(hd.glob("*.js")):
                if fp.is_file():
                    h.update(fp.name.encode("utf-8"))
                    h.update(fp.read_bytes())
        return h.hexdigest()

    old_hook_hash = _hook_bundle_hash(target_root)

    # Backup existing files before overwriting
    if backup_root.exists():
        shutil.rmtree(backup_root, ignore_errors=True)
    backup_root.mkdir(parents=True, exist_ok=True)

    updated_files: list[str] = []
    for rel, content in sorted(staged.items()):
        dest = target_root / rel
        if dest.exists() and dest.is_file():
            bk_dest = backup_root / rel
            bk_dest.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(dest, bk_dest)
        _atomic_write_bytes(dest, content)
        updated_files.append(rel)

    new_hook_hash = _hook_bundle_hash(target_root)
    hook_changed = bool(new_hook_hash and new_hook_hash != old_hook_hash)

    new_info = read_local_version(target_root)
    return {
        "success": True,
        "new_version": new_info["version"],
        "changelog": new_info.get("changelog", ""),
        "updated_files": updated_files,
        "hook_changed": hook_changed,
        "backup_dir": str(backup_root),
        "skipped_unsafe": skipped_unsafe,
        "error": "",
    }


def download_and_apply_update(base_dir: Path, zip_url: str, timeout: int = 30) -> dict[str, Any]:
    """Download an update archive from zip_url and apply it to base_dir."""
    if not zip_url:
        return {"success": False, "error": "Thiếu đường dẫn tải gói cập nhật (zip_url)."}
    try:
        zip_bytes = _fetch_bytes(zip_url, timeout=timeout)
    except Exception as exc:
        return {"success": False, "error": f"Không thể tải gói cập nhật: {exc}"}
    return apply_zip_update(zip_bytes, Path(base_dir))


def _collect_runtime_files(base_dir: Path) -> list[tuple[Path, str]]:
    """Collect only clean runtime files for the portable ZIP package."""
    root = Path(base_dir).resolve()
    collected: list[tuple[Path, str]] = []

    for filename in sorted(ALLOWED_ROOT_FILES):
        fp = root / filename
        if fp.exists() and fp.is_file():
            collected.append((fp, filename))

    core_dir = root / "core"
    if core_dir.is_dir():
        for fp in sorted(core_dir.glob("*.py")):
            if fp.is_file():
                collected.append((fp, f"core/{fp.name}"))

    hook_dir = root / "hook"
    if hook_dir.is_dir():
        for fp in sorted(hook_dir.glob("*.js")):
            if fp.is_file():
                collected.append((fp, f"hook/{fp.name}"))

    return collected


def build_portable_package(base_dir: Path, output_dir: Path) -> dict[str, Any]:
    """Build a clean portable ZIP package ready to send to friends."""
    root = Path(base_dir).resolve()
    out_root = Path(output_dir).resolve()
    out_root.mkdir(parents=True, exist_ok=True)

    info = read_local_version(root)
    version = info["version"]
    safe_ver = re.sub(r"[^0-9A-Za-z._-]", "_", version)
    zip_name = f"TikTok_LIVE_AutoRestart_v{safe_ver}.zip"
    zip_path = out_root / zip_name

    files = _collect_runtime_files(root)
    rel_set = {rel for _, rel in files}
    missing = [req for req in REQUIRED_ARCHIVE_FILES if req not in rel_set]
    if missing:
        return {
            "success": False,
            "error": f"Thiếu file runtime khi đóng gói: {', '.join(missing)}",
        }

    top_folder = "TikTok_LIVE_AutoRestart"
    packaged_names: list[str] = []
    with zipfile.ZipFile(zip_path, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=9) as zf:
        for abs_path, rel_posix in files:
            arcname = f"{top_folder}/{rel_posix}"
            zf.write(abs_path, arcname=arcname)
            packaged_names.append(arcname)

    return {
        "success": True,
        "zip_path": str(zip_path),
        "version": version,
        "file_count": len(packaged_names),
        "size_bytes": zip_path.stat().st_size,
        "files": packaged_names,
        "error": "",
    }


def _cli_main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="TikTok LIVE Auto-Restart Packager & Updater")
    parser.add_argument("--package", action="store_true", help="Đóng gói bản Portable ZIP gửi bạn bè")
    parser.add_argument("--output", default="dist", help="Thư mục xuất file ZIP (mặc định: dist)")
    parser.add_argument("--check", action="store_true", help="Kiểm tra phiên bản mới từ GitHub")
    args = parser.parse_args(argv)

    base_dir = Path(__file__).resolve().parent.parent

    if args.package:
        out_dir = Path(args.output)
        if not out_dir.is_absolute():
            out_dir = base_dir / out_dir
        res = build_portable_package(base_dir, out_dir)
        if not res.get("success"):
            print(f"[LOI] {res.get('error')}")
            return 1
        size_kb = res["size_bytes"] / 1024.0
        print("==========================================")
        print(f"  DONG GOI THANH CONG (v{res['version']})")
        print("==========================================")
        print(f"File ZIP : {res['zip_path']}")
        print(f"So file  : {res['file_count']} file sach (khong rac)")
        print(f"Dung luong: {size_kb:.1f} KB")
        return 0

    if args.check:
        res = check_for_update(base_dir)
        print(json.dumps(res, ensure_ascii=False, indent=2))
        return 0

    parser.print_help()
    return 0


if __name__ == "__main__":
    raise SystemExit(_cli_main())
