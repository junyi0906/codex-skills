"""Local, explicit artifact checks. No project command is run by a lifecycle hook."""
import hashlib
import json
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
import xml.etree.ElementTree as ET
import zipfile

from check_cases import has_content, load, matches


class Invalid(ValueError):
    pass


def require(ok, reason):
    if not ok:
        raise Invalid(reason)


def digest(data):
    return hashlib.sha256(data).hexdigest()


def fingerprint(filename):
    path = Path(filename)
    require(path.is_file(), "文件缺失或不是普通文件")
    h = hashlib.sha256()
    with path.open("rb") as src:
        for chunk in iter(lambda: src.read(256 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def fingerprints(paths):
    return {str(p): fingerprint(p) for p in paths}


def markdown_body(text):
    """Exclude HTML comments, including multiline and unclosed comments."""
    return re.sub(r"<!--.*?(?:-->|\Z)", "\n", text, flags=re.S)


def exact_pair(expected, observed):
    require(not expected.samefile(observed), "预期和实测必须是两个独立文件")
    left, right = load(expected), load(observed)
    require(matches(left, right), "逐项比对发现差异、漏项或无效值")
    return len(left)


def program(name):
    value = shutil.which(name)
    require(value, "需要安装 " + name)
    return value


def run(command, timeout=60):
    try:
        result = subprocess.run(command, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                stderr=subprocess.PIPE, timeout=timeout, check=False)
    except subprocess.TimeoutExpired:
        raise Invalid("检查程序超时")
    require(result.returncode == 0, "检查程序没有成功执行，请单独核对工具输出")
    return result.stdout


def text_nodes(data):
    tree = ET.fromstring(data)
    return "".join(t.text or "" for t in tree.iter() if t.tag.endswith("}t"))


def snapshot_png(path):
    from PIL import Image
    with Image.open(path) as image:
        require(image.format == "PNG" and min(image.size) > 1, "截图尺寸或格式错误")
        require(len(set(image.convert("L").resize((128, 128)).getdata())) > 1,
                "渲染结果为空白或纯色，请人工核实")
    return str(path)


def render_pdf(path, output, pages=None):
    info = run([program("pdfinfo"), str(path)]).decode(errors="replace")
    result = re.search(r"(?m)^Pages:\s*(\d+)", info)
    require(result and 0 < int(result[1]) <= 300, "页数未知、为空或超过单次 300 页上限")
    count = int(result[1])
    require(pages is None or count == pages, "实际渲染页数与演示稿不一致")
    run([program("pdftoppm"), "-scale-to", "900", "-png", str(path), str(output / "p")], 120)
    images = sorted(output.glob("p-*.png"))
    require(len(images) == count, "有页面未渲染")
    return [snapshot_png(f) for f in images]


def render_slides(path, output):
    with zipfile.ZipFile(path) as archive:
        slides = [n for n in archive.namelist() if re.fullmatch(r"ppt/slides/slide\d+\.xml", n)]
        require(0 < len(slides) <= 300, "演示稿缺少页面或超过单次 300 页上限")
        for name in slides:
            ET.fromstring(archive.read(name))
    with tempfile.TemporaryDirectory() as folder:
        office = program("soffice")
        run([office, "-env:UserInstallation=" + Path(folder).resolve().as_uri(), "--headless",
             "--convert-to", "pdf", "--outdir", folder, str(path)], 120)
        pdf = Path(folder) / (path.stem + ".pdf")
        require(pdf.is_file(), "未能导出演示稿")
        return render_pdf(pdf, output, len(slides))


def render_html(path, output, dependencies):
    # Only serve this local directory through a synthetic origin. No file:// access or live site.
    from urllib.parse import quote, unquote, urlsplit
    import mimetypes
    from playwright.sync_api import sync_playwright
    root = path.parent.resolve()
    origin = "https://review.invalid"
    def serve(route):
        url = urlsplit(route.request.url)
        candidate = root / unquote(url.path).lstrip("/")
        if (url.scheme != "https" or url.netloc != "review.invalid"
                or not candidate.resolve().is_relative_to(root) or not candidate.is_file()):
            return route.abort()
        data = candidate.read_bytes()
        if dependencies.setdefault(str(candidate), digest(data)) != digest(data):
            return route.abort()
        route.fulfill(body=data, content_type=mimetypes.guess_type(candidate.name)[0]
                      or "application/octet-stream")
    pictures, visible = [], []
    with sync_playwright() as pw:
        chrome = "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"
        binary = chrome if Path(chrome).is_file() else None
        browser = pw.chromium.launch(headless=True, executable_path=binary, chromium_sandbox=True)
        try:
            for w, h in [(1280, 800), (360, 780)]:
                ctx = browser.new_context(viewport={"width": w, "height": h}, service_workers="block",
                                          accept_downloads=False)
                ctx.route("**/*", serve)
                if hasattr(ctx, "route_web_socket"):
                    ctx.route_web_socket("**/*", lambda ws: ws.close())
                page = ctx.new_page()
                errors = []
                page.on("pageerror", lambda _: errors.append(1))
                page.on("requestfailed", lambda _: errors.append(1))
                page.goto(origin + "/" + quote(path.name), wait_until="load", timeout=15000)
                page.wait_for_function("document.fonts.status === 'loaded'", timeout=10000)
                png = output / (str(w) + ".png")
                page.screenshot(path=str(png), timeout=10000)
                require(not errors, "网页加载了不可用的资源或出现脚本错误")
                require(page.evaluate("document.documentElement.scrollWidth <= innerWidth + 1"),
                        "页面在 %d 像素宽度出现横向溢出" % w)
                pictures.append(snapshot_png(png))
                # Do not accept comments, script strings or text hidden at a single breakpoint.
                visible.append(page.evaluate("""() => {
                    const it = document.createTreeWalker(document.body, NodeFilter.SHOW_TEXT);
                    let s = '', node;
                    while ((node = it.nextNode())) {
                        const e = node.parentElement;
                        if (!e || ['SCRIPT','STYLE','NOSCRIPT'].includes(e.tagName)) continue;
                        if (e.checkVisibility && !e.checkVisibility({opacityProperty: true,
                            visibilityProperty: true, checkOpacity: true, checkVisibilityCSS: true})) continue;
                        const range = document.createRange();
                        range.selectNodeContents(node);
                        if (Array.from(range.getClientRects()).some(r => r.width && r.height &&
                            r.right > 0 && r.left < innerWidth && r.bottom > 0)) s += node.nodeValue;
                    }
                    return s;
                }"""))
                ctx.close()
        finally:
            browser.close()
    return pictures, visible


def run_suite(folder):
    """Only run on explicit CLI request. Reject empty discovery, skipped and failing tests."""
    require(folder.is_dir(), "测试目录不存在")
    result = subprocess.run([sys.executable, "-B", "-m", "unittest", "discover", "-s", str(folder)],
                            stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE,
                            timeout=120, check=False)
    text = result.stderr.decode(errors="replace").strip()
    n = re.search(r"(?m)^Ran (\d+) tests? in ", text)
    require(result.returncode == 0 and n and int(n[1]) > 0 and text.endswith("\nOK"),
            "测试失败、未执行、包含跳过项或无法核实结果")
    return int(n[1])


def validate(files, positive, negative, pairs, suite, directory, chat=None, dependencies=None,
             need_in=(), views=None):
    """Return non-sensitive measurements and paths. Semantics require a separate review."""
    texts, pictures, facts, web, by_file = [], [], [], [], {}
    views = {} if views is None else views
    if dependencies is None:
        dependencies = {}
    if chat is not None:
        require(has_content(markdown_body(chat)), "聊天正文为空")
        texts.append(markdown_body(chat))
    for index, path in enumerate(files):
        t, w = len(texts), len(web)
        require(path.is_file() and path.stat().st_size, "缺失文件或文件为空")
        suffix = path.suffix.lower()
        images = []
        if suffix in (".html", ".htm", ".pptx", ".pdf"):
            folder = directory / str(index)
            folder.mkdir(mode=0o700)
            if suffix in (".html", ".htm"):
                images, visible = render_html(path, folder, dependencies)
                web.append(visible)
                facts.append("网页桌面与窄屏首屏已渲染")
            else:
                images = render_slides(path, folder) if suffix == ".pptx" else render_pdf(path, folder)
                facts.append("已渲染 %d 页" % len(images))
                if suffix == ".pdf":
                    texts.append(run([program("pdftotext"), str(path), "-"]).decode("utf-8"))
                else:
                    with zipfile.ZipFile(path) as z:
                        texts.extend(text_nodes(z.read(p)) for p in z.namelist()
                                     if re.fullmatch(r"ppt/slides/slide\d+\.xml", p))
        elif suffix == ".svg":
            from review_svg import render_svg
            folder = directory / str(index)
            folder.mkdir(mode=0o700)
            view = render_svg(path, folder)
            views[str(path.resolve())] = view
            texts.append(view["text"])
            images = [snapshot_png(view["picture"])]
            facts.append("已渲染 SVG 并检查可见标签和连线")
        elif suffix == ".docx":
            with zipfile.ZipFile(path) as z:
                text = text_nodes(z.read("word/document.xml"))
                require(has_content(text), "文档没有可核对的正文")
                texts.append(text)
        elif suffix in (".png", ".jpg", ".jpeg", ".webp"):
            from PIL import Image
            with Image.open(path) as image:
                image.verify()
            facts.append("图像可解码")
        else:
            data = path.read_text(encoding="utf-8-sig")
            if suffix in {".md", ".markdown"}:
                data = markdown_body(data)
            require(has_content(data) and "\x00" not in data, "没有可检查的文字或暂不支持该格式")
            if suffix == ".json":
                json.loads(data)
            if suffix == ".py":
                compile(data, str(path), "exec")
            texts.append(data)
        pictures.extend(images)
        by_file[path] = (texts[t:], web[w:])
    checks = [(files[0] if files else None, phrase) for phrase in positive]
    checks.extend((Path(p).absolute(), phrase) for p, phrase in need_in)
    for i, (path, phrase) in enumerate(checks):
        content, visible = by_file[path] if path else (texts, web)
        present = any(phrase in t for t in content) or any(all(phrase in t for t in view) for view in visible)
        require(has_content(phrase) and present,
                "第 %d 条必含内容缺失" % (i + 1))
    for i, phrase in enumerate(negative):
        require(has_content(phrase) and (texts or web) and all(phrase not in t for t in texts)
                and all(phrase not in t for view in web for t in view),
                "第 %d 条禁用内容检查失败" % (i + 1))
    if checks or negative:
        facts.append("文字断言 %d 项" % (len(checks) + len(negative)))
    for expected, observed in pairs:
        facts.append("比对 %d 项" % exact_pair(expected, observed))
    if suite:
        facts.append("运行 %d 个测试" % run_suite(suite))
    return facts, pictures
