"""Refresh the README and local SVG badges from published GitHub releases."""

import json
import re
import subprocess
from pathlib import Path

PACKAGES = {
    "windows": ("Windows x64", "NaiBox-windows-x64.zip"),
    "linux": ("Linux x64", "NaiBox-linux-x64-{}.tar.xz"),
    "openwrt": ("OpenWrt", "NaiBox-OpenWrt-{}.zip"),
}
TAG = re.compile(
    r"(?:(windows|linux|openwrt)-)?(v(\d+)\.(\d+)\.(\d+)(?:-beta\.(\d+))?)"
)


def select_downloads(releases):
    selected = {}
    for release in releases:
        tag = release["tag_name"]
        match = TAG.fullmatch(tag)
        if release["draft"] or not match:
            continue
        platform, version, major, minor, patch, beta = match.groups()
        platform = platform or "windows"  # Original Windows tags are vX.Y.Z.
        preview = release["prerelease"] or beta is not None
        if platform == "windows" and preview:
            continue
        filename = PACKAGES[platform][1].format(version)
        rank = (int(major), int(minor), int(patch), not preview, int(beta or 0))
        if platform in selected and rank <= selected[platform][0]:
            continue
        for asset in release["assets"]:
            if asset["name"] == filename and asset["state"] == "uploaded":
                url = asset["browser_download_url"]
                selected[platform] = (rank, tag, version, url, preview)
                break
    return selected


def replace_once(pattern, value, text):
    updated, count = re.subn(pattern, lambda _: value, text)
    if count != 1:
        raise ValueError(f"Expected exactly one match for {pattern}, got {count}")
    return updated


def update_downloads(releases):
    selected = select_downloads(releases)
    readme = Path("README.md")
    text = readme.read_text(encoding="utf-8")
    for platform, (label, _) in PACKAGES.items():
        if platform not in selected:
            raise ValueError(f"No published package found for {platform}")
        _, tag, version, url, preview = selected[platform]
        edition = "测试版" if preview else "正式版"
        if platform == "windows":
            edition = "免安装版"
            url = url.replace(f"/download/{tag}/", "/latest/download/")
        title = f"下载 {label} {version} {edition}"
        badge = Path(f"assets/download-{platform}.svg")
        svg = badge.read_text(encoding="utf-8")
        svg = replace_once(r"<title>.*?</title>", f"<title>{title}</title>", svg)
        svg = replace_once(r'(?<=id="version">)[^<]+', version, svg)
        badge.write_text(svg, encoding="utf-8", newline="\n")
        src = badge.as_posix()
        text = replace_once(
            rf'<a href="[^"]+"><img src="{re.escape(src)}" alt="[^"]*"></a>',
            f'<a href="{url}"><img src="{src}" alt="{title}"></a>',
            text,
        )
    readme.write_text(text, encoding="utf-8")
    return selected["windows"][1]


if __name__ == "__main__":
    endpoint = "repos/{owner}/{repo}/releases?per_page=100"
    output = subprocess.check_output(["gh", "api", endpoint, "--paginate", "--slurp"])
    pages = json.loads(output)
    print(update_downloads(release for page in pages for release in page))
