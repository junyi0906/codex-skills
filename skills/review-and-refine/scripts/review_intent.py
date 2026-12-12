"""Read the current user's request locally. Never infer a budget from subject matter."""
import json
import re
import unicodedata
from typing import NamedTuple, Optional
from review_scope import scope_for


class Request(NamedTuple):
    requested: bool = False
    limit: Optional[int] = None
    answer: bool = False
    peer: bool = False
    questions: bool = False
    scope: Optional[dict] = None


NUM = dict(zip("零一二三四五", range(6)), 两=2)
COUNT = r"(?:[0-9]+|[零一二两三四五六七八九十百千]+|one|two|three|four|five|zero|once|twice)"
UNIT = r"(?:轮|遍|次|回|趟|rounds?\b|passes?\b|times?\b)"
QUANTITY = re.compile(r"(?<![0-9.一二两三四五六七八九十百千零])(" + COUNT + r")\s*(" + UNIT + r")")
LIMIT = r"(?:最多|至多|上限(?:为|是)?|不超过|总共|一共|up to|at most)"
REVIEW = re.compile(
    r"自[审检查评]|复[审核查验检]|重审|审[核查阅校稿]|评审|验收|走查|校对|核对|检查|检验|把关|"
    r"(?:再|重新|帮我|仔细|从头|反复|来回|自己|本次|这次)(?:仔细|认真)?[审查过核看]|"
    r"[审查核过看](?=(?:上|个|它|一共|总共|足)?\s*" + COUNT + r"\s*" + UNIT + r")|"
    r"\b(?:self[- ]?)?(?:review|recheck|check|double[- ]check|audit|proofread)\b|\$review-and-refine\b")
CREATE = re.compile(
    r"(?:写|做|改|整理|优化|实现|设计|制作|开发|修复|生成|更新|新建|创建|调整|润色|给我|"
    r"完善|帮我出|补充|导出|重构|重排|搭建|美化).{0,60}"
    r"(?:文章|文稿|界面|页面|原型|文案|方案|报告|表格|产品|网页|应用|系统|脚本|技能|工具|功能|程序|"
    r"代码|文档|通知|公告|邮件|幻灯片|演示稿|稿件|新稿|文件|网站|海报|图表|简历|设计|流程图|架构图|ppt|skill|html|pdf|docx)|"
    r"(?:文章|界面|页面|功能|公告|通知|代码|文档|ppt|skill|设计|稿子).{0,16}(?:改好|修好|改一下|调整一下|重新做)|"
    r"(?:发现|找出|有).{0,15}问题.{0,15}(?:优化|修改|修正|修好|修复|改好)|"
    r"\b(?:write|create|build|fix|implement|edit|update|design)\b.{0,60}"
    r"\b(?:page|app|document|report|article|feature|skill|deck|website|script|file)\b")
DIAGRAM = re.compile(r"(?:画|绘制|生成|制作|补画|重做|整理|设计|给我).{0,50}"
                     r"(?:思维导图|脑图|架构图|流程图|时序图|消息流转图)|"
                     r"\b(?:draw|create|redraw)\b.{0,50}\b(?:mind map|flowchart|sequence diagram)\b")
HANDOFF = re.compile(r"(?:据此|照图|按图|照着图|只看图).{0,12}(?:实现|开发|编码|编写|拆分)|"
                     r"(?:开发依据|工程交接|用于开发|供开发实施)")
DIAGRAM_OBJECT = r"(?:架构(?:图)?|组件(?:关系|结构)|模块(?:关系|结构)|流程图|思维导图|时序图|脑图)"
OBJECT_FIRST = re.compile(r"(?:把|将|请|需要|希望|得|要).{0,38}" + DIAGRAM_OBJECT
                          + r".{0,14}(?:画出来|画成图|绘出来|绘成图|绘制出来|画清楚|分层画|逐层展开)")
RUN_ON_OUTPUT = re.compile(r"(?:用|拿|对|把|将|给).{0,36}?"
                           r"(?:图|终稿|成品|最终版|交付件|文档|报告|页面|原件|文件)"
                           r"(?:来|再|重新|实际|实地|现场|完整|直接|从头|实|整套|跑个|\s){0,8}"
                           r"(?:跑|测|验|核)(?:上|个|足)?\s*(" + COUNT + r")\s*" + UNIT
                           + r"(?:验收|自检|复验)?(?:即可|就行|吧)?$")


def draws_diagram(part):
    if OBJECT_FIRST.search(part) and not re.search(r"(?:不用|无需|不要|不必|别|不需要).{0,28}(?:画|绘|展开)", part):
        return True
    match = DIAGRAM.search(part)
    if not match or re.search(r"(?:不用|无需|不要|不必|别)(?:再|重新)?$", part[:match.start()]):
        return False
    return not re.match(r"(?:的)?(?:标题|字号|字体|颜色|配色|边框|背景色|线宽).{0,12}(?:改|换|调|加粗)", part[match.end():])
# A limit on edits to a specific component is not a prohibition on all work.
READ_ONLY = re.compile(
    r"(?:do not|don't) (?:edit|change|modify)|read[- ]only|只(?:读(?:审查|评审)?|(?:给|提|要)(?:出)?(?:评审|审核|审查)?(?:意见|建议)|列问题|解释|审阅并给意见)|"
    r"只(?:检查|评审|审阅|看看|看)(?:$|[,。!]|不改|不修)|"
    r"(?:不要|不许|别|禁止|不必|不)(?:直接|再)?(?:修|更)?改(?:动)?(?:原[文稿件]|任何内容|文件|文章|正文)?(?=$|[,。!\n])")
REPORT = re.compile(
    r"^(?:我想了解|我想知道|请确认|请说明|请问|为什么|有没有|如何|怎么|请?解释|请?介绍|能否说明|是否|你知道|假如|假设|例如|比如|举例|如果|默认|以后|今后|除非|只有)|"
    r"(?:什么意思|如何使用|有什么区别|是怎么|怎么用|怎么[样做]|都检查了|检查了啥|几轮|多少遍|说的是|意思是|解释为什么|"
    r"了没有|是否通过|没有(?:工作|执行|自动|生效)|工作原理|审核结果|审核会(?:议|开)|已经做完|"
    r"是否[要需]|了吗|过吗|真的.*过|[吗么呢]$|有没有[做过跑])")
PAST = re.compile(r"(?:上次|上回|上轮|以前|之前|刚才|昨天|原来|上一轮|已经|刚刚|当时|曾经|做过|跑过|检查过|审过|(?:检[查验]|自[审检]|[审查看跑做过核])了)")
UNCLEAR = re.compile(
    r"(?:未定|待定|没决定|不确定|是否|选项|待选|还没选|尚未选|不要跳过|别跳过|不跳过|不取消|十几|几次|若干)|"
    r"[-−负+]\s*[0-9零一二两三四五]|"
    + COUNT + r"\s*" + UNIT + r"?\s*(?:至|到|或|~|[-–—/])\s*" + COUNT)
SKIP = re.compile(r"^(?:(?:这次|本次|请|就|先|今天|本轮|直接|可以|改好后)\s*)*"
                  r"(?:不用|无需|不要|跳过|不做|不必|免去|取消)\s*(?:再|做|本次|这次|自动|交付|进行)*"
                  r"(?:自[审检查]|复审|复核)(?:了|即可|就行)?$")
QUOTED = re.compile(r"(?ms)^[ \t]*>[^\n]*|\x60{3}.*?(?:\x60{3}|\Z)|\x60[^\x60\n]*\x60|"
                    r"“[^”]*”|‘[^’]*’|「[^」]*」|『[^』]*』|"
                    r'"[^"\n]*"|(?<!\w)\x27[^\x27\n]*\x27(?!\w)|《[^》]*》')
WRAPPER = "<send_user_message_question_reply>"
SELF_ACTION = r"(?:自[审检查评]|自我(?:检查|审查|复核)|自己(?:先|再)?(?:检查|复查|复核|审查|审核|校对))"
TOOL_NAME = r"(?:\$?review-and-refine(?![a-z0-9_-])|交付自审|(?:自[审检查评]|审核|复核)\s*(?:技能|工具|skill))"
SELF_REQUEST = re.compile(
    r"^\$review-and-refine\b|(?:请用|使用|启用|调用|用|\buse\s+)\s*(?:新的?|新版|这个|一次|the\s+)?" + TOOL_NAME +
    r"|(?:^|交付|交稿|改完|完成|请|先|再|并|需要|这次|本次|最多|至多|进行|做|前|后|你)\s*(?:一次|仔细|认真)?" + SELF_ACTION +
    r"(?!\s*(?:的\s*)?(?:规则|约定|说明|文档|报告|流程|机制|技能|工具|skill|记录|结果|轮数|次数|清单|稿))" +
    r"|" + SELF_ACTION + r"(?=一下(?:吧|吗)?$)|\b(?:please\s+)?self[- ]review\b(?!\s+(?:policy|rules?|skill|tool|report))")


def number(word):
    if word in NUM:
        return NUM[word]
    if len(word) == 1 and word in "012345":
        return int(word)
    return dict(zero=0, one=1, two=2, three=3, four=4, five=5, once=1, twice=2).get(word)


def direct_answer(text):
    # A user may select a round count and give the delivery instruction in one reply.
    head, sep, rest = text.partition(",")
    if (sep and re.fullmatch(r"(?:选\s*)?" + COUNT + r"\s*" + UNIT, head.strip())
            and re.match(r"(?:直接|原样|先发|只做基础|仅做基础|跳过自审)", rest.lstrip())
            and not QUANTITY.search(rest)):
        text = head.strip()
    m = re.fullmatch(r"(?:选|就|按|选第|最多|上限|至多|这次选)?\s*(" + COUNT + r")\s*" + UNIT +
                     r"?(?:\s*[,、]?\s*(?:跳过自审|只做基础检查.*|不自审|就好|即可))?[.!。]?", text)
    if m:
        return number(m[1])
    if SKIP.fullmatch(text.rstrip("!。.")):
        return 0
    return None


def user_answer(text):
    # A reply is evidence only for a question about the review budget, never e.g. a rating.
    try:
        data = json.loads(text.split(">", 1)[1].rsplit("<", 1)[0])
        answers = [item["answer"] for item in data if isinstance(item, dict)
                   and isinstance(item.get("question"), str) and isinstance(item.get("answer"), str)
                   and re.search(r"自[审检查]|交付复核|review-and-refine", item["question"], re.I)
                   and re.search(r"(?:几|多少|[0-5五])\s*(?:次|遍|轮|回)", item["question"])]
    except (ValueError, TypeError, IndexError):
        return None
    if len(answers) == 1:
        return direct_answer(unicodedata.normalize("NFKC", answers[0]).strip().lower())
    return None


PEER = re.compile(r"(?:独立(?:审查|评审|审核|复核)|盲审)")
ASK_AGAIN = re.compile(r"(?:你能|能不能|能|可不可以|可以|能否)(?:请|再|帮我|帮忙|重新|给我|把|替我|对|用).{0,35}"
                       r"(?:检查|审核|复核|复查|自审|自检|审查|把关|校对|看|过)")
OLD_OBJECT = re.compile(r"(?:之前|上次|刚才|上回|原来|上一版).{0,14}(?:稿|图|文档|方案|报告|设计|成品|材料)")


def clauses(text):
    """A question or an old instruction must not cancel a later independent request."""
    for sentence in re.split(r"(?<=[。!?;\n])|(?<=\.)\s+", text):
        parts = [x.strip() for x in re.split(r"[,;。!?\n]+", sentence) if x.strip()]
        for i, part in enumerate(parts):
            if (ASK_AGAIN.search(part) or re.match(r"^(?:能不能|能否|能|可以|可不可以)\s*" + SELF_ACTION, part) or
                    (QUANTITY.search(part) and re.search(r"^(?:请|再帮我|用.*(?:审核|自审|自检|复核).{0,4}(?:技能|skill))", part)) or
                    (ASK_AGAIN.search(sentence) and QUANTITY.search(part) and REVIEW.search(part))):
                part = part.rstrip("吗呢")
            elif i == len(parts) - 1 and sentence.rstrip().endswith("?"):
                continue
            # An explicit change of time starts a new scope even without a comma.
            part = re.split(r"(?=这次|本次|现在请)", part)[-1] if PAST.search(part) else part
            if REPORT.search(part) or re.search(r"(?:原话|例子|示例|原文|例句|样例|提示词|测试输入)(?:是|为|写着|:)\s*", part):
                continue
            if re.search(r"(?:把|将)\s*" + SELF_ACTION + r"\s*(?:" + COUNT + r"\s*" + UNIT +
                         r")?\s*(?:写入|写进|加到|加入|作为|当作)", part):
                continue
            if PAST.search(part) and not SKIP.fullmatch(part) and not (OLD_OBJECT.search(part) and re.search(r"请|帮我|重新|再|给我|把", part)):
                continue
            yield part


def bound_count(part, positions):
    """Only a repetition of this action is a budget. Other jobs and measurements are separate."""
    found = []
    if re.search(r"\b(?:once|twice)\b", part):
        found.extend(number(x) for x in re.findall(r"\b(?:once|twice)\b", part))
    cursor = 0
    for m in QUANTITY.finditer(part):
        before, after = part[:m.start()], part[m.end():].strip()
        if before.endswith("第"):
            continue
        # “检查三次” describes a repetition. “检查三次预算变更” counts the subject.
        if (m[2] == "次" and after and not re.match(
                r"(?:就|后|再|并|即可|为止|确保|之后|别|不要|\.|[吧啊呀哦]|再?做|可以|发现|就行|[审查复自检核])", after)):
            continue
        while cursor < len(positions) and positions[cursor].end() <= m.start():
            cursor += 1
        left = positions[cursor - 1].end() if cursor else -1
        right = positions[cursor].start() if cursor < len(positions) else None
        if left >= 0:
            between = before[left:].strip()
            if re.search(r"最近|过去|近|前|第|失败|登录|发布|重试|执行|打印|调用|访谈|会议|迭代|改稿|修改|运行测试|重发|转发|发给|发我|导出|生成", between):
                continue
            if after and re.match(r"(?:发生|失败|成功|登录|发布|重试|运行|加载|调用|会议|记录|日志|访谈|提交|请求|操作|接口|报错|的)", after):
                continue
        elif right is None or not re.fullmatch(r"\s*(?:的|独立|完整|交付|全面|认真|仔细|严格|反复|质量|自我|人工|深度|自动|重新|再|新|\s)*", part[m.end():right]):
            continue
        found.append(number(m[1]))
    return found


def scope_text(prompt):
    text = unicodedata.normalize("NFKC", prompt)
    return "。".join(",".join(clauses(piece)) for piece in re.split(r"[。\n;!]+", text))


def interpret(prompt, waiting=False):
    """Separate task, current directive, and explicit number. No writes, network or defaults."""
    if not isinstance(prompt, str):
        return Request()
    text = prompt.strip()
    if text.startswith(WRAPPER):
        n = user_answer(text)
        return Request(limit=n, answer=n is not None)
    if text.startswith("# Files mentioned by the user:") and "## My request:" in text:
        text = text.split("## My request:", 1)[1].strip()
    if text.startswith(("<", "# AGENTS.md instructions")):
        return Request()
    def strip_quote(m):
        name = m[0][1:-1].strip().lower()
        if re.fullmatch(TOOL_NAME, name) and re.search(r"(?:用|启用|使用|调用|通过|use)\s*$", text[:m.start()], re.I):
            return name
        return " "
    original = unicodedata.normalize("NFKC", text)
    text = unicodedata.normalize("NFKC", QUOTED.sub(strip_quote, text)).strip().lower()
    # An example used to test the trigger is data, not a second instruction.
    text = re.sub(r"(?:测试输入|测试样例|原话|原文|例句|举例|例如|示例|比如|样例)\s*[:：][^。;!?\n]*", " ", text)
    if waiting:
        n = direct_answer(text)
        if n is not None:
            return Request(limit=n, answer=True)
    if not text or (READ_ONLY.search(text) and not re.search(r"(?:用|调用|启用|use)\s*" + TOOL_NAME, text)):
        return Request()
    parts = list(clauses(text))
    # A spoken correction can name the architecture before the action. It is still a drawing task.
    diagram = any(draws_diagram(p) or (re.search(r"思维导图|流程图|时序图|架构图|脑图|流转图|flowchart|mind map", p)
                  and re.search(r"检查|看一下|复查|审查|核对|自审|评审|review", p)
                  and not re.search(r"不要|不用|不必|无需|标题|字号|字体|颜色|配色|线宽", p)) for p in parts)
    creation = diagram or any(CREATE.search(p) for p in parts)
    review = opted_in = uncertain = peer = False
    options, caps = [], []
    for p in parts:
        # Mentioning or changing a skill, or repeating one local check, is not invoking it.
        invoke = re.search(r"(?:用|启用|调用|通过|use)\s*(?:(?:新|新版|新的|这个|the)\s*)?" + TOOL_NAME, p)
        if invoke and re.match(r"的(?:规则|文档|参考|说明|触发|配置|例子)", p[invoke.end():]):
            continue
        if not invoke and re.search(r"交付自审|自审\s*(?:技能|skill)|review-and-refine", p):
            if re.search(r"(?:修改|检查|优化|调整|完善|查看|打开|介绍|修复|更新|同步|删除|发布|安装|配置|帮我改|把).{0,12}(?:交付自审|自审\s*(?:技能|skill)|review-and-refine)|"
                         r"交付自审(?:的|技能|skill|规则|怎么|有|还|需要)", p):
                continue
        if not invoke and not re.search(r"自审|自查|自检|自己|复审|审核技能|self[- ]review", p):
            if local_check(p, creation):
                continue
        # A run explicitly requested on the deliverable belongs to the current review.
        # A model/test job, its retry count, and a quoted or historical request do not.
        run = RUN_ON_OUTPUT.search(p)
        if (run and re.search(r"自[检审]|验收|复验|验证成品|核验(?:版本|文件)", text)
                and not re.search(r"不要|不必|不用|无需|假设|示例", p)):
            review = True
            options.append(number(run[1]))
            continue
        # A stand-alone count can finish an immediately preceding review instruction.
        if review and re.fullmatch(r"(?:或者|也可|还是|或|改成|换成)\s*" + COUNT + r"\s*" + UNIT + r".*", p):
            uncertain = True
        if SKIP.fullmatch(p):
            review = True
            options.append(0)
            continue
        if re.search(r"(?:不要|别|不)跳过自[审检]", p):
            opted_in = review = True
            continue
        # Scope negation to the action, and preserve a separate peer obligation.
        if re.search(r"(?:请勿|不要|禁止|不必|别|不再|不用|不能|取消|暂不|无需|不需要).{0,8}(?:审|查|核|自检|校对|验收|把关|过[个上]?[0-9一二两三四五])", p):
            continue
        asks_for_review = bool(invoke or SELF_REQUEST.search(p))
        opted_in |= asks_for_review
        independent = bool(PEER.search(p))
        peer |= independent
        # A request to resend a review report or edit a skill describes the object, not an audit.
        hits = [m for m in REVIEW.finditer(p) if asks_for_review or not re.match(
            r"\s*(?:的\s*)?(?:文件|材料|报告|清单|规则|约定|意见|结果|记录|流程|机制|技能|工具|skill)",
            p[m.end():])]
        if asks_for_review:
            review = True
        if not hits and not independent:
            if review:
                short = re.fullmatch(r"(?:来|做|跑|用|共|就)?\s*(" + COUNT + r")\s*" + UNIT +
                                     r"(?:就好|即可|就行|就够了)?[. ]*", p)
                if short:
                    options.append(number(short[1]))
                    continue
            cap = re.fullmatch(r"(?:这次|本次)?\s*" + LIMIT + r"\s*(" + COUNT + r")\s*" + UNIT + r"[. ]*", p)
            if cap:
                caps.append(number(cap[1]))
            continue
        counts = bound_count(p, hits)
        explicit = bool(re.search(r"自[审检查]|复[审核检]|重审|\$review-and-refine|(?:审|核|检查|检验).{0,6}(?:技能|skill)", p))
        addressed = bool(re.search(r"这[版份个]|这张|全文|文[稿档]|草稿|终稿|成品|方案|设计|报告|流程图|交付前|改完|从头|上一版|draft|document", p))
        directive = bool(re.search(r"请|帮|再|重新|务必|仔细|从头|please|again", p))
        repeated = directive and re.search(r"核对|检查|审核|审查|校对|把关|复验|review", p)
        if QUANTITY.search(p) and not counts and not (explicit or independent):
            continue
        if not (counts or explicit or independent or repeated or (addressed and directive and "看看" not in p)):
            continue
        # Disallow inferring a budget from the subject of a status/account/log query.
        if not (counts or explicit or independent or addressed) and not re.search(
                r"再|重新|仔细|逐项|认真|从头|把关|again", p):
            continue
        review = True
        uncertain |= bool(UNCLEAR.search(p))
        options.extend(counts)
    if review:
        options.extend(caps)
    limit = options[0] if len(options) == 1 and not uncertain else None
    if not (opted_in or (review and limit is not None)):
        return Request()
    scope = scope_for(scope_text(original), diagram)
    questions = diagram or bool(scope["sources"]) or any(HANDOFF.search(p) for p in parts)
    return Request(True, limit, waiting and not creation and limit is not None, peer, questions, scope)


def local_check(part, creation):
    """A repeat count for a specific subtask isn't the budget for a whole review."""
    if not re.search(r"(?:检查|核对|查验|复核|复查|校对|审核|验算|确认)", part):
        return False
    if re.search(r"有没有|有无|是否|(?:里|中|内)的|第.{1,5}[章节行列项段页]|"
                 r"合计|总额|金额|漏页|页码|数字|错[别]?字|拼写|语法|格式|电话|日期|抬头|税额|总价|行号", part):
        return True
    if creation and re.search(r"(?:再|然后|之后|后)(?:重新)?检查\s*[一1]遍", part):
        return True
    # Preserve "再核对两遍" and references to a whole draft. A named subtask
    # before or after the count (e.g. 核对两遍每个人的姓名) stays a normal check.
    return bool(re.search(r"(?:检查|核对|复核|校对)", part) and QUANTITY.search(part)
                and re.search(r"(?:这[份张个版次]|每[个行项张]|该).{1,24}的.{1,24}", part))


def withdrawn(text):
    """An unambiguous instruction to stop this review, including during a host turn."""
    if not isinstance(text, str) or text.lstrip().startswith(("<", "# AGENTS.md")):
        return False
    text = unicodedata.normalize("NFKC", QUOTED.sub(" ", text)).strip().lower()
    if re.fullmatch(r"(?:这次|改成)?\s*[0零]\s*轮[。.!]?", text):
        return True
    return any(SKIP.fullmatch(p) or re.fullmatch(r"(?:请|这次|本次)?(?:交付)?自[审检](?:改成|改为|选|最多)?\s*[0零]\s*轮", p)
               for p in clauses(text))
