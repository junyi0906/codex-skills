"""A lower bound on scope from the request, independent of what the author submits."""
import hashlib
import re
import unicodedata


def seal(text):
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def normalized(text):
    return re.sub(r"\s+", "", unicodedata.normalize("NFKC", text).lower())


def source_id(text):
    return seal(normalized(text).strip("“”‘’「」『』《》\"'"))


ROLE = re.compile(r"(通知|操作卡|主图|流程图|思维导图|架构图|方案|报告|正文|公告|讲稿|邮件|手册|附录|附件|表格|清单|海报|说明书)(?:中|里|上|内)?$")


def item_groups(text):
    """Only split explicit lists. Do not treat ordinary conjunctions in prose as a contract."""
    for match in re.finditer(r"(?:(?:必须|务必|至少|分别|需要|须)(?:要)?(?:包含|包括|画出|列出|覆盖|写清|说明|展示|提供|交付|写明|注明)|"
                             r"(?<![不未])(?:包含|包括))"
                             r"[:：]?\s*([^。；;，,！!？?\n]+)", text):
        prefix = text[:match.start()].rstrip()
        if prefix.endswith(("不", "无需", "不用", "不要", "不必")):
            continue
        role = ROLE.search(prefix)
        # Chinese lists also use commas. Stop before the next instruction.
        continuous = [match[1]]
        rest = re.split(r"[。；;！!？?\n]", text[match.end():], 1)[0]
        for tail in re.split("[,，]", rest)[1:]:
            tail = tail.strip()
            if not tail or re.search(r"自审|自检|复查|审核|必须|务必|(?:请|先|再|最后|还要|需要|禁止|不能|注意|不要|并且|同时|另外|尽量|最多)|"
                                     r"交付前|完成后|^.{1,8}(?:要|须|应|包含|包括)", tail):
                break
            continuous.append(tail)
        group = re.split(r"、|以及|和|(?<!参)与|(?<!涉)及(?!时|格)", "、".join(continuous))
        if len(group) > 1 or role:
            for x in group:
                if x.strip():
                    yield x.strip(), role[1] if role else ""


def required_items(text):
    return list(dict.fromkeys(item for item, _ in item_groups(text)))


def scope_for(text, diagram=False):
    counts = {"二": 2, "两": 2, "三": 3, "四": 4, "五": 5, "六": 6, "七": 7, "八": 8, "九": 9, "十": 10}
    minimum = 1
    for m in re.finditer(r"(?<![0-9])([2-9]|[1-9][0-9]|[两二三四五六七八九十])\s*(?:份|个|张)\s*(?:独立的?)?(?:文件|成品|交付物)", text):
        prefix = text[:m.start()].rstrip()
        if re.search(r"(?:不必|不用|不要|无需|无须|别)[^,，。]{0,8}$", prefix):
            continue
        if (re.search(r"(?:交付|生成|输出|写|提供|制成|做成|出具|导出|给我|提交)(?:这|共|为)?$", prefix)
                or not (re.search(r"(?:合并|合成|整合|参考|根据|从|读取|提取|对比|对照|汇总)[^,，。]{0,10}$", prefix)
                        or re.match(r"(?:合并|合成|整合|汇总|中的|里的)", text[m.end():]))):
            minimum = max(minimum, int(m[1]) if m[1].isdigit() else counts[m[1]])
    if (re.search(r"(?:分别(?:制作|交付|写|提供)|两份独立).{1,20}(?:、|和|及|与).{1,20}|"
                  r"(?:、|和|及|与).{1,20}各一份", text) and not re.search(r"合并|合成|整合", text)):
        minimum = max(minimum, 2)
    owners = {}
    for item, owner in item_groups(text):
        if owner:
            owners.setdefault(source_id(item), []).append(owner)
    return dict(diagram=diagram, minimum=minimum, sources=[source_id(v) for v in required_items(text)],
                owners=owners)


def merge_scope(old, extra):
    old, extra = old or {}, extra or {}
    owners = {}
    for scope in (old, extra):
        for key, roles in scope.get("owners", {}).items():
            owners[key] = sorted(set(roles) | set(owners.get(key, [])))
    return dict(diagram=bool(old.get("diagram") or extra.get("diagram")),
                minimum=max(old.get("minimum", 1), extra.get("minimum", 1)),
                owners=owners,
                sources=list(dict.fromkeys(old.get("sources", []) + extra.get("sources", []))))


def anchors(text):
    """Keep no question or answer text. Match specific answer terms or offered choices."""
    parts = re.findall(r"[\u4e00-\u9fff]{2,}|[a-z0-9]+", normalized(text))
    return {seal(w) for p in parts for w in ([p] if p.isascii() else
            [p[i:i + 2] for i in range(len(p) - 1)])
            if w not in {"还是", "或者", "这个", "这份", "哪个", "什么", "是否", "用来", "如何", "需要", "确认", "可以", "选择"}}


def reply_kind(text, bound, terms):
    value = normalized(text).strip("。.!！")
    if re.search(r"等我|待我|还没|没定|未定|没决定|未决定|不确定|没确定|未确定|没(?:有)?确认|未确认|暂不|先等|等一下|再说|待定|"
                 r"我[去先]?问|问一下|我[再先]?想|先别|先不|稍后|回头|等.{0,10}确认|notdecided|waitfor", value):
        return "wait"
    if re.search(r"[?？]|吗$|呢$|怎么|为什么|多少|什么|哪[一里个些]|能否|是否|还是|或者|谁|进度|看看|"
                 r"^(?:谢谢|好的?|收到|继续|知道了|明白|ok|嗯)$", value):
        return "aside"
    if re.search(r"(?:由你|你(?:自己|来|自行)?|交给你)(?:全权)?(?:定|决定|选择|判断|做主|看着办)|按你的(?:判断|建议|方案)", value):
        return "answer"
    # A free-form answer needs a relation to this question. The bound UI or an
    # explicit answer prefix also works for open questions without shared words.
    common = anchors(text) & set(terms)
    if (bound or re.match(r"^(?:答复|回答|答案|我确认|我的选择)(?:是|为|:).+", value)
            or re.fullmatch(r"(?:我?选|用|按)?(?:第?[一二三四五六七八九十1-9]个?|[a-e]|前者|后者)(?:项|种|方案)?", value)
            or (common and (common == anchors(text) or re.search(
                r"^(?:我)?(?:选|用|给|让|供|按|就|定为|定在|面向)|(?:给|供|面向|选择|确定用|确认用|用来|是给).{1,24}(?:用|看|读|操作|处理|使用)(?:$|的)", value)))):
        return "answer"
    return "aside"

