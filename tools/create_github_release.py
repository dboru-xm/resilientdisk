#!/usr/bin/env python3
"""用 GitHub REST API 创建/更新 Release 并上传附件（纯标准库，无需 gh CLI）。

适用场景：网页端 Release 页面 404 / 打不开，或想在 CI/本地一条命令完成
“建 tag Release + 上传 zip + 输出下载地址”。

前置条件
--------
1. GitHub 上已有仓库（可以是 Gitee 主仓库的只读镜像），例如
   ``your-name/resilientdisk``；
2. 生成 Token（二选一）：
   - Fine-grained token：Repository permissions → **Contents: Read and write**；
   - Classic token：勾选 ``repo``（公开仓库也可只勾 ``public_repo``）。
3. 把 Token 放进环境变量（不要写进文件/命令行历史）：

   ```powershell
   $env:GITHUB_TOKEN = "ghp_xxx"
   ```

用法
----
::

    # 1) 只检查 token / 仓库，不创建
    python tools/create_github_release.py --repo your-name/resilientdisk --check

    # 2) 创建 v1.0.1 Release 并上传 zip
    python tools/create_github_release.py ^
        --repo your-name/resilientdisk ^
        --tag v1.0.1 ^
        --name "ResilientDisk V1.0.1" ^
        --body-file docs/RELEASE_NOTES_V1.0.1.md ^
        --asset dist/resilientdisk-V1.0.1-win64.zip

    # 3) Release 已存在时更新说明并替换同名附件
    python tools/create_github_release.py --repo ... --tag v1.0.1 ^
        --body-file docs/RELEASE_NOTES_V1.0.1.md ^
        --asset dist/resilientdisk-V1.0.1-win64.zip --update --replace-assets

    # 4) 预演（只打印将要执行的 API，不发请求）
    python tools/create_github_release.py --repo ... --tag v1.0.1 --asset ... --dry-run

说明
----
* ``--target`` 指定从哪个分支/commit 建 tag（默认仓库默认分支）；
* 附件名默认取文件名；上传后打印 ``browser_download_url``；
* 若 tag 已存在 Release，默认直接复用；加 ``--update`` 会 PATCH 说明；
* 409/422 等错误会把 GitHub 返回的 message 原样打印，便于判断是权限、
  tag 冲突还是附件重名。
"""

from __future__ import annotations

import argparse
import json
import mimetypes
import os
import sys
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

DEFAULT_API = "https://api.github.com"
DEFAULT_UPLOAD = "https://uploads.github.com"
USER_AGENT = "resilientdisk-release-tool/1.0"


class GitHubError(RuntimeError):
    """带 HTTP 状态码与 GitHub 返回内容的错误。"""

    def __init__(self, status: int, message: str, body: str = ""):
        super().__init__(f"HTTP {status}: {message}")
        self.status = status
        self.body = body


def _request(
    method: str,
    url: str,
    token: str,
    payload: dict | None = None,
    data: bytes | None = None,
    content_type: str | None = None,
    timeout: float = 120.0,
) -> tuple[int, dict | list | None, bytes]:
    headers = {
        "Authorization": f"Bearer {token}",
        "Accept": "application/vnd.github+json",
        "X-GitHub-Api-Version": "2022-11-28",
        "User-Agent": USER_AGENT,
    }
    body: bytes | None = data
    if payload is not None:
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        headers["Content-Type"] = "application/json; charset=utf-8"
    elif content_type:
        headers["Content-Type"] = content_type
    request = urllib.request.Request(url, data=body, headers=headers, method=method)
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            raw = response.read()
            parsed = json.loads(raw.decode("utf-8")) if raw else None
            return response.status, parsed, raw
    except urllib.error.HTTPError as exc:
        raw = exc.read()
        text = raw.decode("utf-8", errors="replace")
        try:
            detail = json.loads(text).get("message", text)
        except (ValueError, AttributeError):
            detail = text
        raise GitHubError(exc.code, str(detail), text) from exc
    except urllib.error.URLError as exc:
        raise GitHubError(0, f"网络错误: {exc.reason}") from exc


def _api(api_base: str, path: str) -> str:
    return api_base.rstrip("/") + path


def _repo_path(repo: str, suffix: str = "") -> str:
    owner, _, name = repo.partition("/")
    if not owner or not name:
        raise SystemExit(f"错误：--repo 必须是 owner/repo 形式，收到 {repo!r}")
    return f"/repos/{urllib.parse.quote(owner)}/{urllib.parse.quote(name)}{suffix}"


def get_release_by_tag(api_base: str, token: str, repo: str, tag: str) -> dict | None:
    try:
        _status, data, _raw = _request(
            "GET",
            _api(api_base, _repo_path(repo, f"/releases/tags/{urllib.parse.quote(tag, safe='')}")),
            token,
        )
    except GitHubError as exc:
        if exc.status == 404:
            return None
        raise
    return data if isinstance(data, dict) else None


def create_release(
    api_base: str,
    token: str,
    repo: str,
    tag: str,
    name: str,
    body: str,
    target: str | None,
    draft: bool,
    prerelease: bool,
) -> dict:
    payload = {
        "tag_name": tag,
        "name": name or tag,
        "body": body,
        "draft": bool(draft),
        "prerelease": bool(prerelease),
    }
    if target:
        payload["target_commitish"] = target
    _status, data, _raw = _request(
        "POST", _api(api_base, _repo_path(repo, "/releases")), token, payload=payload
    )
    if not isinstance(data, dict):
        raise GitHubError(0, "创建 Release 后未返回 JSON")
    return data


def update_release(api_base: str, token: str, repo: str, release_id: int, name: str, body: str) -> dict:
    payload = {"name": name, "body": body}
    _status, data, _raw = _request(
        "PATCH",
        _api(api_base, _repo_path(repo, f"/releases/{release_id}")),
        token,
        payload=payload,
    )
    if not isinstance(data, dict):
        raise GitHubError(0, "更新 Release 后未返回 JSON")
    return data


def _asset_id(release: dict, name: str) -> int | None:
    for asset in release.get("assets") or []:
        if asset.get("name") == name:
            return int(asset.get("id"))
    return None


def delete_asset(api_base: str, token: str, repo: str, asset_id: int) -> None:
    _request("DELETE", _api(api_base, _repo_path(repo, f"/releases/assets/{asset_id}")), token)


def upload_asset(
    upload_base: str,
    token: str,
    repo: str,
    release_id: int,
    path: Path,
    replace: bool,
    api_base: str,
    release: dict,
) -> dict:
    name = path.name
    existing = _asset_id(release, name)
    if existing is not None:
        if not replace:
            raise GitHubError(
                422,
                f"附件 {name} 已存在（id={existing}）；加 --replace-assets 覆盖，或先手动删除",
            )
        print(f"  - 删除同名旧附件 id={existing} ...")
        delete_asset(api_base, token, repo, existing)
    mime = mimetypes.guess_type(name)[0] or "application/octet-stream"
    owner, _, repo_name = repo.partition("/")
    url = (
        f"{upload_base.rstrip('/')}/repos/"
        f"{urllib.parse.quote(owner)}/{urllib.parse.quote(repo_name)}"
        f"/releases/{release_id}/assets?name={urllib.parse.quote(name)}"
    )
    print(f"  - 上传 {name}（{path.stat().st_size} 字节，{mime}）...")
    with path.open("rb") as handle:
        payload = handle.read()
    _status, data, _raw = _request(
        "POST", url, token, data=payload, content_type=mime
    )
    if not isinstance(data, dict):
        raise GitHubError(0, "上传附件后未返回 JSON")
    return data


def _read_body(args) -> str:
    if args.body_file:
        return Path(args.body_file).read_text(encoding="utf-8")
    return args.body or ""


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="创建/更新 GitHub Release 并上传附件（GitHub REST API，纯标准库）。",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=(
            "示例:\n"
            "  $env:GITHUB_TOKEN='ghp_xxx'\n"
            "  python tools/create_github_release.py --repo you/resilientdisk --check\n"
            "  python tools/create_github_release.py --repo you/resilientdisk --tag v1.0.1 "
            "--name 'ResilientDisk V1.0.1' --body-file docs/RELEASE_NOTES_V1.0.1.md "
            "--asset dist/resilientdisk-V1.0.1-win64.zip\n"
        ),
    )
    parser.add_argument("--repo", required=True, help="GitHub 仓库，owner/repo")
    parser.add_argument("--tag", default="v1.0.1", help="Release tag，默认 v1.0.1")
    parser.add_argument("--name", default=None, help="Release 标题，默认同 tag")
    parser.add_argument("--body", default="", help="Release 说明（纯文本/Markdown）")
    parser.add_argument("--body-file", default=None, help="从文件读取 Release 说明")
    parser.add_argument("--target", default=None, help="从哪个分支/commit 建 tag（默认仓库默认分支）")
    parser.add_argument("--asset", action="append", default=[], help="要上传的附件，可重复")
    parser.add_argument("--draft", action="store_true", help="创建为草稿")
    parser.add_argument("--prerelease", action="store_true", help="标记为预发布")
    parser.add_argument("--update", action="store_true", help="Release 已存在时更新标题/说明")
    parser.add_argument(
        "--replace-assets", action="store_true", help="同名附件已存在时删除后重传"
    )
    parser.add_argument("--dry-run", action="store_true", help="只打印计划，不发请求")
    parser.add_argument(
        "--check", action="store_true", help="只验证 token 与仓库权限，不创建 Release"
    )
    parser.add_argument("--api-base", default=DEFAULT_API, help="GitHub API 根地址")
    parser.add_argument(
        "--upload-base", default=DEFAULT_UPLOAD, help="GitHub 附件上传根地址"
    )
    args = parser.parse_args(argv)

    token = os.environ.get("GITHUB_TOKEN") or os.environ.get("GH_TOKEN")
    if not token:
        print(
            "错误：未找到 GITHUB_TOKEN（或 GH_TOKEN）。\n"
            "  PowerShell: $env:GITHUB_TOKEN = \"ghp_xxx\"\n"
            "  需要 Contents: Read and write 权限。",
            file=sys.stderr,
        )
        return 2

    body = _read_body(args)
    name = args.name or args.tag
    assets = [Path(item).expanduser() for item in args.asset]
    for asset in assets:
        if not asset.is_file():
            print(f"错误：附件不存在: {asset}", file=sys.stderr)
            return 2

    if args.dry_run:
        print("[dry-run] 将执行：")
        print(f"  POST {args.api_base}{_repo_path(args.repo, '/releases')}")
        print(
            json.dumps(
                {
                    "tag_name": args.tag,
                    "name": name,
                    "body_bytes": len(body.encode("utf-8")),
                    "target_commitish": args.target,
                    "draft": args.draft,
                    "prerelease": args.prerelease,
                },
                ensure_ascii=False,
                indent=2,
            )
        )
        for asset in assets:
            print(
                f"  POST {args.upload_base}/repos/{args.repo}/releases/<id>/assets"
                f"?name={urllib.parse.quote(asset.name)}  ({asset.stat().st_size} 字节)"
            )
        return 0

    try:
        # 1) 校验 token / 仓库
        status, repo_data, _ = _request(
            "GET", _api(args.api_base, _repo_path(args.repo)), token
        )
        if not isinstance(repo_data, dict):
            print("错误：仓库信息异常", file=sys.stderr)
            return 2
        print(f"仓库 OK：{repo_data.get('full_name')}（private={repo_data.get('private')}）")
        if args.check:
            perms = (repo_data.get("permissions") or {})
            print(f"权限：{json.dumps(perms, ensure_ascii=False)}")
            print("Token / 仓库检查通过。")
            return 0

        # 2) 查找或创建 Release
        release = get_release_by_tag(args.api_base, token, args.repo, args.tag)
        if release:
            release_id = int(release["id"])
            print(f"Release 已存在：{release.get('html_url')}（id={release_id}）")
            if args.update:
                release = update_release(
                    args.api_base, token, args.repo, release_id, name, body
                )
                print("已更新 Release 标题/说明。")
            else:
                print("未指定 --update，保留原说明。")
        else:
            print(f"创建 Release {args.tag} ...")
            release = create_release(
                args.api_base,
                token,
                args.repo,
                args.tag,
                name,
                body,
                args.target,
                args.draft,
                args.prerelease,
            )
            release_id = int(release["id"])
            print(f"创建成功：{release.get('html_url')}")

        # 3) 上传附件
        for asset in assets:
            info = upload_asset(
                args.upload_base,
                token,
                args.repo,
                release_id,
                asset,
                args.replace_assets,
                args.api_base,
                release,
            )
            print(f"  附件 OK：{info.get('name')}（{info.get('size')} 字节）")
            print(f"  下载地址：{info.get('browser_download_url')}")
        print(f"\nRelease 页面：{release.get('html_url')}")
        return 0
    except GitHubError as exc:
        print(f"\n错误：{exc}", file=sys.stderr)
        if exc.status in (401, 403):
            print(
                "  提示：检查 Token 是否过期、是否有 Contents: Read and write 权限；"
                "组织仓库可能还需要 SSO 授权。",
                file=sys.stderr,
            )
        elif exc.status == 404:
            print(
                "  提示：仓库名是否正确、Token 是否有权访问该仓库；"
                "网页 404 也可能是仓库尚未创建或改名为镜像仓库。",
                file=sys.stderr,
            )
        elif exc.status == 422:
            print("  提示：tag 已存在、附件重名，或字段不合法（加 --replace-assets / --update）。", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
