"""Measure visible labels and simple routes on a trusted, static SVG. CLI only."""
import base64
from pathlib import Path

from artifact_checks import require

# Take a baseline and hide each candidate in turn. A visible contribution must
# change actual pixels. A DOM bounding box alone also exists beneath a cover.
MEASURE = r"""async source => {
    const doc = new DOMParser().parseFromString(source, 'image/svg+xml');
    const svg = doc.documentElement;
    if (svg.localName !== 'svg' || svg.namespaceURI !== 'http://www.w3.org/2000/svg' ||
        svg.querySelector('parsererror, script, foreignObject, animate, animateMotion, animateTransform, set'))
        return {error: '需要带命名空间、无脚本的静态 SVG'};
    document.body.appendChild(document.importNode(svg, true));
    const root = document.querySelector('svg');
    await document.fonts.ready;
    const rect = root.getBoundingClientRect();
    const w = Math.ceil(rect.width), h = Math.ceil(rect.height);
    if (!w || !h || w*h > 18000000 || Math.max(w,h)>16000)
        return {error: '图幅无法完整测量，请按原比例分区复核'};
    const canvas = document.createElement('canvas');
    canvas.width = w; canvas.height = h;
    const ctx = canvas.getContext('2d', {willReadFrequently:true});
    async function paint() {
        const img = new Image();
        const xml = new XMLSerializer().serializeToString(root);
        const url = URL.createObjectURL(new Blob([xml], {type:'image/svg+xml'}));
        try {
            img.src = url;
            await img.decode();
            ctx.fillStyle = 'white'; ctx.fillRect(0,0,w,h);
            ctx.drawImage(img,0,0,w,h);
        } finally { URL.revokeObjectURL(url); }
    }
    await paint();
    const png = canvas.toDataURL().split(',')[1];
    const ref = ctx.getImageData(0,0,w,h).data;
    const labels = [], paths = [];
    const startTime = performance.now();
    async function changes(e, bounds, threshold, samples) {
        const l=Math.max(0,Math.floor(bounds.left-rect.left)-1);
        const t=Math.max(0,Math.floor(bounds.top-rect.top)-1);
        const r=Math.min(w,Math.ceil(bounds.right-rect.left)+1);
        const b=Math.min(h,Math.ceil(bounds.bottom-rect.top)+1);
        if (r<=l || b<=t) return false;
        const old = e.getAttribute('style');
        e.style.setProperty('opacity','0','important');
        await paint();
        if (old===null) e.removeAttribute('style'); else e.setAttribute('style',old);
        const data=ctx.getImageData(l,t,r-l,b-t).data;
        const different = (x,y) => {
            if(x<l||x>=r||y<t||y>=b) return false;
            const i=(y*w+x)*4, j=((y-t)*(r-l)+x-l)*4;
            return Math.max(Math.abs(ref[i]-data[j]), Math.abs(ref[i+1]-data[j+1]),
                            Math.abs(ref[i+2]-data[j+2]))>25;
        };
        if(samples) {
            // A line hidden through the middle can still contribute pixels at both ends.
            let gap=0, hits=0;
            for(const p of samples) {
                const x=Math.floor(p.x-rect.left), y=Math.floor(p.y-rect.top);
                let hit=false;
                for(let i=x-2; i<=x+2&&!hit; i++)
                    for(let j=y-2; j<=y+2&&!hit; j++) hit=different(i,j);
                if(hit) { gap=0; hits++; }
                else if(++gap>Math.min(4,Math.ceil(samples.length/5))) return false;
            }
            return hits>=samples.length*0.7;
        }
        let n=0;
        for(let y=t;y<b;y++) for(let x=l;x<r;x++)
            if(different(x,y) && ++n>=threshold) return true;
        return false;
    }
    for(const e of root.querySelectorAll('text,line,polyline,path')) {
        if(performance.now()-startTime>45000) return {error:'图形测量超时，仍未核验全部图形'};
        if(e.closest('defs,marker,symbol,clipPath,mask,pattern,metadata,desc,title')) continue;
        const box=e.getBoundingClientRect(), css=getComputedStyle(e);
        if (e.localName==='text') {
            if (!box.width || !box.height || box.left<rect.left-1 || box.right>rect.right+1 ||
                box.top<rect.top-1 || box.bottom>rect.bottom+1) continue;
            if (!await changes(e,box,5)) continue;
            const clone=e.cloneNode(true);
            const spans=clone.querySelectorAll('tspan');
            for(const [i,s] of [...e.querySelectorAll('tspan')].entries())
                if (!await changes(s,s.getBoundingClientRect(),3)) spans[i].remove();
            const name=clone.textContent.trim();
            if(name) labels.push([name,box.left,box.top,box.right,box.bottom]);
            continue;
        }
        if(css.stroke==='none'||!parseFloat(css.strokeWidth)||!parseFloat(css.strokeOpacity)) continue;
        const length=e.getTotalLength();
        if(length<6 || !Number.isFinite(length)) continue;
        const m=e.getScreenCTM();
        const point=d=>e.getPointAtLength(d).matrixTransform(m);
        let a=point(0), b=point(length);
        if(Math.hypot(b.x-a.x,b.y-a.y)<6) continue;
        const count=Math.min(600,Math.max(10,Math.ceil(length/4)));
        const samples=Array.from({length:count},(_,i)=>point((i+0.5)*length/count));
        if(!await changes(e,box,5,samples)) continue;
        if(css.markerStart!=='none' && css.markerEnd==='none') [a,b]=[b,a];
        paths.push([a.x,a.y,b.x,b.y, css.markerStart!=='none' && css.markerEnd!=='none']);
    }
    return {png,labels,paths};
}"""


def nearest(labels, x, y):
    distances = sorted((max(left - x, x - right, 0)**2 + max(top - y, y - bottom, 0)**2, name)
                       for name, left, top, right, bottom in labels)
    if not distances or distances[0][0] > 90**2:
        return None
    if len(distances) > 1 and distances[0][0] == distances[1][0]:
        return None
    return distances[0][1]


def render_svg(path, folder):
    from playwright.sync_api import sync_playwright
    chrome = Path("/Applications/Google Chrome.app/Contents/MacOS/Google Chrome")
    with sync_playwright() as pw:
        browser = pw.chromium.launch(headless=True, executable_path=str(chrome) if chrome.is_file() else None,
                                     chromium_sandbox=True)
        try:
            ctx = browser.new_context(offline=True, service_workers="block", accept_downloads=False)
            ctx.route("**/*", lambda route: route.abort())
            page = ctx.new_page()
            page.set_content("""<!doctype html><meta http-equiv="Content-Security-Policy"
              content="default-src 'none'; style-src 'unsafe-inline'; img-src data: blob:;"><body></body>""")
            result = page.evaluate(MEASURE, path.read_text(encoding="utf-8-sig"))
        finally:
            browser.close()
    require("error" not in result, result.get("error"))
    picture = folder / "view.png"
    picture.write_bytes(base64.b64decode(result["png"], validate=True))
    labels, edges = result["labels"], set()
    names = [row[0] for row in labels]
    for x1, y1, x2, y2, both in result["paths"]:
        a, b = nearest(labels, x1, y1), nearest(labels, x2, y2)
        if a and b and a != b and names.count(a) == names.count(b) == 1:
            edges.add((a, b))
            if both:
                edges.add((b, a))
    return {"picture": str(picture), "text": "\n".join(names), "edges": edges}

