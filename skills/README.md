# Media Core 使用与安装

[项目首页](https://zt18211674869-droid.github.io/MediaCrawler/) · [演示与示例指令](https://zt18211674869-droid.github.io/MediaCrawler/demo.html) · [MCP 配置图解](https://zt18211674869-droid.github.io/MediaCrawler/skills/mcp/guaikei/index.html)

| 环节 | 用途 | 交付 | 手册与演示 |
| --- | --- | --- | --- |
| [接通社媒数据](mcp/guaikei/README.md) | 准备服务权限，在客户端配置连接。先查几条公开内容，核对平台、原文和来源链接。 | 可用连接与样本 | [使用手册](https://zt18211674869-droid.github.io/MediaCrawler/skills/mcp/guaikei/overview.html) · [演示](https://zt18211674869-droid.github.io/MediaCrawler/demo.html#1) |
| [批量采集帖子和评论](guaikei-collect/SKILL.md) | 选小红书或抖音，确认关键词、时间范围和数量上限。按需采集评论、回复和作者信息。 | 采集结果 Excel | [使用手册](https://zt18211674869-droid.github.io/MediaCrawler/skills/guides/guaikei-collect.html) · [演示](https://zt18211674869-droid.github.io/MediaCrawler/demo.html#2) |
| [建立三级标签字典](voc-taxonomy-builder/SKILL.md) | 用样本或研究要求定义标签。写清每个标签的适用条件，以及容易混淆的情况。 | 标签字典 Excel | [使用手册](https://zt18211674869-droid.github.io/MediaCrawler/skills/guides/voc-taxonomy-builder.html) · [演示](https://zt18211674869-droid.github.io/MediaCrawler/demo.html#3) |
| [逐条打标并核对原文](voc-excel-tagger/SKILL.md) | 同时选择字典和原始数据表，指定分析列。逐条判断，校验标签编码和原文证据，回填到结果表。 | 带标签和证据的 Excel | [使用手册](https://zt18211674869-droid.github.io/MediaCrawler/skills/guides/voc-excel-tagger.html) · [演示](https://zt18211674869-droid.github.io/MediaCrawler/demo.html#4) |
| [形成研究报告](social-voc-analysis/SKILL.md) | 说明要回答的业务问题，提供原始材料和已有标签。报告列出样本范围、统计分母、典型原声与局限。 | 可追溯的 HTML 报告 | [使用手册](https://zt18211674869-droid.github.io/MediaCrawler/skills/guides/social-voc-analysis.html) · [演示](https://zt18211674869-droid.github.io/MediaCrawler/demo.html#5) |

## 安装

1. 选择需要的技能目录，完整复制，保留脚本、模板、参考资料和测试。四个目录分别是 `guaikei-collect`、`voc-taxonomy-builder`、`voc-excel-tagger` 和 `social-voc-analysis`。无需安装 `mcp` 和 `guides`。
2. 例如，Codex 项目可使用 `<项目>/.agents/skills/<技能名>/SKILL.md`，个人范围可使用 `~/.agents/skills/<技能名>/SKILL.md`。已有同名版本时先备份，避免重复安装。其他客户端按各自的技能目录配置。
3. 准备能读写工作文件、运行 Python 的客户端。建议 Python 3.11。建字典、打标需要本机浏览器和 openpyxl，可在实际使用的 Python 环境运行 `python -m pip install openpyxl`。脚本相对路径以对应技能目录为起点。
4. 重新加载客户端，打开演示，复制所需步骤的指令并替换研究对象、数据文件和数量。先小范围验证输出，再处理完整数据。
5. 在线采集、补采需要已授权的 GUAIKEI MCP。服务权限与额度单独管理，凭据只放在客户端配置中。本地分析无需连接社媒服务。使用外部模型时仍需遵守团队的数据处理要求。

## 如何交接

采集后保留原表和来源。建字典后记录版本，将原表和字典一起交给打标技能。生成报告时附上研究问题、原表、可用的标签结果及统计口径，抽查原文和分母。各步可按需独立执行。
