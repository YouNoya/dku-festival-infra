"""Build an allowlisted Vercel bundle for the public evaluator experience."""
import argparse
from datetime import datetime
from pathlib import Path
from shutil import copyfile


ROOT = Path(__file__).resolve().parents[1]
DEMO_FILES = ("index.html", "app.js", "styles.css", "data/s1.json", "assets/s1-recovery.png")
FESTIVAL_FILES = ("index.html", "assets/festival.css", "assets/festival.js", "assets/campus-stage.webp")
TEMPLATE_FILES = (
    "vercel.json", "package.json", "package-lock.json", "api/notices.js", "api/publish-notices.js",
    "lib/notice-storage.js", "lib/notice-snapshot.js", "public/index.html", "public/assets/review.css",
    "api/festival-admin.js", "api/festival-session.js", "lib/festival-owner.js",
    "public/festival/admin.html", "public/festival/assets/admin.js", "public/festival/assets/owner-button.js",
    "public/festival/assets/admin.css",
    "public/demo/timeline.js",
    "public/demo/approval.html", "public/demo/approval.js", "public/demo/growth.html", "public/demo/growth.js",
    "api/s1-live.js", "api/s1-control.js", "api/festival-route.js", "lib/s1-relay.js", "public/demo/live.html", "public/demo/live.css", "public/demo/live.js",
)


def copy_files(source, destination, names):
    for file in names:
        output = destination / file
        output.parent.mkdir(parents=True, exist_ok=True)
        copyfile(source / file, output)


def wrap_page(path, label, *, notice_admin=False):
    html = path.read_text(encoding="utf-8")
    admin = ('<a id="owner-notice-action" class="review-admin" href="/festival/admin" hidden>공지 등록</a>'
             if notice_admin else "")
    bar = ('  <nav class="review-return" aria-label="기말과제 체험">'
           f'<a href="/">체험 홈으로</a><span>{label}</span>{admin}</nav>')
    if html.count("</head>") != 1 or html.count("<body>") != 1:
        raise ValueError("Unexpected HTML for evaluator navigation.")
    owner_script = ('  <script src="/festival/assets/owner-button.js" defer></script>\n' if notice_admin else "")
    html = html.replace("</head>", '  <link rel="stylesheet" href="/assets/review.css">\n' + owner_script + '</head>')
    skip = html.index("</a>", html.index("<body>")) + len("</a>")
    path.write_text(html[:skip] + "\n" + bar + html[skip:], encoding="utf-8")


def build(output):
    output.mkdir(parents=True, exist_ok=True)
    if any(output.iterdir()):
        raise FileExistsError("Choose a new empty output directory.")
    copy_files(ROOT / "review-site", output, TEMPLATE_FILES)
    copy_files(ROOT / "notice-api" / "festival", output / "public" / "festival", FESTIVAL_FILES)
    copy_files(ROOT / "demo", output / "public" / "demo", DEMO_FILES)
    wrap_page(output / "public" / "festival" / "index.html", "Solid Cloud 축제 공지 · 조회 전용", notice_admin=True)
    demo = output / "public" / "demo"
    copyfile(demo / "index.html", demo / "archive.html")
    copyfile(ROOT / "review-site" / "public" / "demo" / "index.html", demo / "index.html")
    wrap_page(demo / "index.html", "Solid Cloud 최신 공개 S1")
    wrap_page(demo / "archive.html", "Solid Cloud 12월 4일 실측 보관본")
    return output


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    default = ROOT / ".local" / "review-site" / datetime.now().strftime("bundle-%Y%m%d-%H%M%S-%f")
    parser.add_argument("--output", type=Path, default=default)
    args = parser.parse_args()
    print(build(args.output.resolve()))


if __name__ == "__main__":
    main()
