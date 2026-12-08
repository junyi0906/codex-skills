# Codex 技能集

按任务选择需要的中文 Codex 技能。每项技能都可以独立安装，也可以搭配使用。

| 技能 | 什么时候用 |
| --- | --- |
| [表达规范](skills/audience-facing-copy/SKILL.md) | 写文章、改文案、审阅界面文字时，把读者关心的事实、条件和下一步说清楚，保留作者本人的语气。 |
| [做产品](skills/product-design-review/SKILL.md) | 判断一个需求值不值得做，梳理角色、权限和业务流程，或把原型评审意见写成可以验证的验收条件。 |
| [交付自审](skills/review-and-refine/SKILL.md) | 制作或修改文章、文档、界面、产品或 PPT 等成品时，先请你选 0 到 5 轮，0 表示跳过。自审时分别核验实际结果和设计效果，发现问题就修后复验，没发现也会换个情形再试。达标可提前结束，交付时附关键证据。 |

## 安装

在 Codex 中输入下面这句话。只需要一项时，在指令中保留对应的目录即可。

```text
请用 $skill-installer 从 https://github.com/junyi0906/codex-skills 安装 skills/audience-facing-copy、skills/product-design-review 和 skills/review-and-refine。
```

若希望在所有项目中自动发起询问，可将下面这条规则加入 Codex 的用户级 `AGENTS.md`。

> 制作或修改供人直接阅读、操作或演示的成品时，交付前主动按 `review-and-refine` 询问本次自审轮数。收到选择后执行，本次已选则沿用。纯咨询、原样提取和只给评审意见的请求按原范围处理。

## 交付自审的可选自动检查

安装技能后仍可直接按文字规范自审。若要让本机 Codex 在结束前核对实测记录，按[自动验收说明](skills/review-and-refine/references/automatic-review.md)登记并审阅三个 Hook。需要 macOS 或 Linux、Python 3.9 及以上和支持 Hooks 的本地 Codex。

程序记录本次轮数和成品版本，缺少检查、版本变化或独立审查未返回时会要求继续处理。它只核对已登记的项目，不能保证所有主观判断正确，也不替代发布系统的权限控制。运行记录和渲染截图只留在本机。

## 使用示例

```text
$audience-facing-copy 帮我改这段服务延期通知，让客户一眼看到新的交付时间、受影响的订单和联系谁。
$product-design-review 客服希望给订单加一个「撤回」按钮。根据下面的业务规则，判断哪些状态允许撤回、谁有权限，以及怎么验收。
$review-and-refine 把这版流程改到可以交付，本次最多自审 2 轮。保留已经确认的申请页，从经办人接手的位置走一遍，发现影响办理的问题就修，修完再验。
```

## 来源与许可

「表达规范」和「做产品」参考了上游资料，出处、版本和相应的许可说明见各自目录。

- [表达规范的来源与许可](skills/audience-facing-copy/LICENSE-xdstack.txt)
- [做产品的来源与许可](skills/product-design-review/SOURCES.txt)
