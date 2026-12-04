# Media Core · 社媒用户研究工具箱

**[打开 Media Core 网页](https://zt18211674869-droid.github.io/MediaCrawler/) · [查看五步演示](https://zt18211674869-droid.github.io/MediaCrawler/demo.html) · [安装技能](skills/README.md) · [配置 GUAIKEI MCP](https://zt18211674869-droid.github.io/MediaCrawler/skills/mcp/guaikei/index.html)**

Media Core 面向需要整理用户反馈的产品、研究和运营团队。围绕一个研究问题，团队可以采集公开讨论、定义统一的分类规则、给原文打标签，再生成能回查证据的报告。浏览首页时，请使用上方的网页入口。下载后也可以解压并在本地打开 index.html。

## 从哪里开始

没有数据时，从接入和小量试搜开始。已有反馈表时，可以直接建字典。有现成字典时，把字典和原始表一起交给打标技能。只做一次专题研究时，报告技能也能直接分析本地材料。

| 环节 | 用途 | 交付 | 手册与演示 |
| --- | --- | --- | --- |
| [接通社媒数据](skills/mcp/guaikei/README.md) | 准备服务权限，在客户端配置连接。先查几条公开内容，核对平台、原文和来源链接。 | 可用连接与样本 | [使用手册](https://zt18211674869-droid.github.io/MediaCrawler/skills/mcp/guaikei/overview.html) · [演示](https://zt18211674869-droid.github.io/MediaCrawler/demo.html#1) |
| [批量采集帖子和评论](skills/guaikei-collect/SKILL.md) | 选小红书或抖音，确认关键词、时间范围和数量上限。按需采集评论、回复和作者信息。 | 采集结果 Excel | [使用手册](https://zt18211674869-droid.github.io/MediaCrawler/skills/guides/guaikei-collect.html) · [演示](https://zt18211674869-droid.github.io/MediaCrawler/demo.html#2) |
| [建立三级标签字典](skills/voc-taxonomy-builder/SKILL.md) | 用样本或研究要求定义标签。写清每个标签的适用条件，以及容易混淆的情况。 | 标签字典 Excel | [使用手册](https://zt18211674869-droid.github.io/MediaCrawler/skills/guides/voc-taxonomy-builder.html) · [演示](https://zt18211674869-droid.github.io/MediaCrawler/demo.html#3) |
| [逐条打标并核对原文](skills/voc-excel-tagger/SKILL.md) | 同时选择字典和原始数据表，指定分析列。逐条判断，校验标签编码和原文证据，回填到结果表。 | 带标签和证据的 Excel | [使用手册](https://zt18211674869-droid.github.io/MediaCrawler/skills/guides/voc-excel-tagger.html) · [演示](https://zt18211674869-droid.github.io/MediaCrawler/demo.html#4) |
| [形成研究报告](skills/social-voc-analysis/SKILL.md) | 说明要回答的业务问题，提供原始材料和已有标签。报告列出样本范围、统计分母、典型原声与局限。 | 可追溯的 HTML 报告 | [使用手册](https://zt18211674869-droid.github.io/MediaCrawler/skills/guides/social-voc-analysis.html) · [演示](https://zt18211674869-droid.github.io/MediaCrawler/demo.html#5) |

每一步可单独调用。串联时请明确交给下一步的文件、分析列和研究问题，保留记录编号与来源。演示页只展示示例，实际操作在 AI 客户端中进行。在线数据服务由 GUAIKEI 提供，需自行配置授权。

## 目录

- [skills](skills/README.md) 集中存放四个技能、使用手册和 MCP 配置图解。
- [docs](docs/README.md) 保留原文档入口，方便已有链接继续使用。
- [examples](examples/README.md) 收录[微应用生成工具研究复盘](examples/micro-app-social-analysis/review/index.html)等案例。
- [scripts](scripts/README.md) 存放独立工具。各技能所需脚本随技能分发。

在 MediaCrawler 仓库维护 Media Core，分支与提交规则见[协作说明](CONTRIBUTING.md)。
