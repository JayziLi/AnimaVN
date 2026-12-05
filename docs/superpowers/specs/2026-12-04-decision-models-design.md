# Decision 模型:接上市面上的决策模型(连接列表 + 3 种格式)—— 设计

状态:**设计已定(2026-12-04),实施计划 `docs/superpowers/plans/2026-12-04-decision-models.md`**
前置:`2026-10-01-jev-director-design.md`(Jev 标注)、`2026-10-16-jev-page-and-previous-reply.md`(Jev 页)、公开仓库 PR #9(stJL,Google gemini-decision-1 作为可选提供方)
分支:`review/pr9-gemini-decision`(私有 master 85092544 + PR #9 的两个提交)

## 一、背景

- 现在立绘 / 场景 / BGM / CG / 说话人的标签可以交给 Jev(TypeSafe 的判断模型)标,页面和文案都叫「Jev 标注」。
- 2026 年 9–11 月市面上陆续出了好几家同类模型:一次前向、只按输入计费、对选择题直接回每个选项的概率。PR #9 加了 Google 一家,做法是「提供方切换」(每家一组设置)。
- 用户 12-04 定:
  - 改名:界面上「Jev 标注」→「**Decision 模型**」,各插件页的「AI 写 / Jev 标」→「AI 写 / **Decision**」。Jev 以后只作为一条连接的名字出现
  - 市面上的决策模型尽量都支持:做一套自定义接口,用少数几种格式兼容大多数
  - 连接用**列表**存(像聊天连接),不做自动备用
  - 页面:模型设置和「哪几路交给 Decision」放中间,按段测试放右边,右边改成逐句小卡
  - PR #9 先合并,我们的改动叠在上面

## 二、市面上的决策模型(2026-12 调研)

只有三种请求格式:

| 格式 | 谁在用 | 地址 | 鉴权 | 题目 / 答案的样子 | 用量字段 |
|---|---|---|---|---|---|
| **System One** | TypeSafe Jev、OpenRouter(`/api/v1/systemone`,也有 `/api/alpha/decisions`)、阿里云百炼 `decision-model`(`compatible-mode/v1/systemone`)、Telnyx、微软 Decision-1(据二手资料,未核实) | `POST …/v1/systemone` | `Authorization: Bearer` | 请求 `{model, state, questions: {名: {type, instructions, criteria}}}`;答案 `answers: {名: {type, choice, probabilities: {选项: 概率}, confidence}}` | `usage.input_tokens` |
| **Google** | gemini-decision-1 | `POST https://generativelanguage.googleapis.com/v1beta/decisions` | `x-goog-api-key` | 和 System One 一样,只是 `state` 叫 `input`(要字符串或内容块);choice 至少 2 个选项 | `usage.total_input_tokens` |
| **OpenAI** | gpt-6-luna | `POST https://api.openai.com/v1/decisions` | `Authorization: Bearer` | `questions` 是数组,每题带 `name`;choice 的选项是 `choices: [{value, description}]`;答案 `answers` 也是数组,`probabilities: [{value, probability}]`;单题可能回 `type: "refusal"` | `usage.input_tokens` |

另有 Databricks `ai_decide` 自成一种,用的人少,不做。价格(二手资料):Jev / 微软 $0.042 每百万输入,Google / OpenAI $0.10,输出都不收钱;Google 有免费额度。

我们问的题全是 `choice`(judge.py),所以每种格式只需要会「发选择题、收每个选项的概率」。`noul`(是非题)、`score`、`box`、图片、缓存字段都不接。

## 三、连接和格式(后台)

### 3.1 连接列表

- 一条连接 = `{id, name, format, url, model}`,`format` 是 `systemone` / `google` / `openai`。存在 app_settings:
  - `decision.connections`:连接列表(不含 key)
  - `secret.decision_key.<id>`:各条的 key(`secret.` 开头:通用设置接口读不到、导出跳过,和现在一样)
  - `decision.current`:当前那条的 id
- 地址空着 = 这种格式的官方地址;模型名空着 = 这种格式的默认模型(System One `jev-latest`、Google `gemini-decision-1`、OpenAI `gpt-6-luna`)。
- 新建时可选模板(只是预填,存下来就是普通连接):Jev 官方、OpenRouter、阿里百炼(地址里要填工作空间 ID)、Google 官方、OpenAI 官方、自定义。
- 环境变量 `JEV_API_KEY` / `JEV_BASE_URL` / `JEV_MODEL` 照旧认:设了就多出一条只读的「Jev(环境变量)」连接并且固定为当前。PR #9 新加的 `DECISION_PROVIDER`、`GOOGLE_DECISION_*` 还没发布过,去掉。
- 删掉当前那条:当前变成「没有」,标注请求照「还没填 key」处理(503),页面提示选一条。环境变量那条删不了、改不了。

### 3.2 老设置自动搬过来

第一次读到没有 `decision.connections` 时:
- `secret.jev_key` + `jev.endpoint` → 一条「Jev」连接(System One),设为当前
- PR #9 的 `secret.google_decision_key` + `google_decision.endpoint` 有值 → 一条「Google」连接;`jev.provider` 是 `google` 时它是当前
- 老的几行留着不删(退回旧版后端还能用),以后不再读

### 3.3 三种格式的换算

每种格式一个小模块(`app/annotate/formats/`),都做三件事:把 `(model, state, questions)` 变成请求体和请求头;把回来的 JSON 变成统一的 `{题名: {type: "choice", choice, probabilities: {…}, confidence}}` 和输入 token 数;把出错的响应变成一句话。

- **System One**:原样发,原样收(现在的逻辑)。
- **Google**:沿用 PR #9 的 `google_decision.py`:`state` 转成 JSON 字符串放 `input`;`x-goog-api-key`,地址不是 googleapis 或 key 以 `sk-` 开头时多带一个 `Bearer`(中转常只认它);用量读 `total_input_tokens`;HTTP 400 的 `error.code`(`safety`、`prohibited_content` 等)照原样报出来。
- **OpenAI**:题目 map → 数组(`name` = 题名,`choices` = `[{value: 选项, description: 说明}]`);`state` 转成 JSON 字符串放 `input`;答案数组按 `name` 变回 map,`probabilities` 数组变回 `{选项: 概率}`;`refusal` 的题当没答。
- **只有一个选项的题**:所有格式都直接本地判成它(概率 1.0),不发请求(PR #9 的做法,原来只用于 Google)。
- 「过了 1.5 秒还没回就再发一份、先回来的算」保留,所有格式都用。

### 3.4 接口

- `GET /api/annotate/connections`:列表(每条带 `has_key`、是不是当前、来自环境变量没有)
- `POST /api/annotate/connections`、`PUT /api/annotate/connections/{id}`、`DELETE /api/annotate/connections/{id}`
- `PUT /api/annotate/connections/{id}/key`:只能写、不能读;空串 = 删掉
- `PUT /api/annotate/current`:设当前
- `POST /api/annotate/connections/{id}/test`:用那条连接问一道小题,回耗时或报错原文
- `GET /api/annotate/status`:当前连接的摘要(名字、格式、有没有 key、地址、模型名),原来的字段名保留
- `/lines`、`/test`、`/warmup` 都用当前连接
- PR #9 的 `PUT /provider` 和 `/key`、`/endpoint` 上的 `provider` 参数去掉;旧的 `/key`、`/endpoint` 去掉(前后端一起发,不用兼容)

### 3.5 用量

- 新表 `decision_usage(day, connection_id, requests, input_tokens)`,主键 `(day, connection_id)`。新表靠 `create_all` 建,不用迁移步骤。
- 搬老设置时把 `jev_usage` 的历史记到「Jev」那条连接名下(只搬一次,`jev_usage` 本身不动)。
- `GET /api/annotate/usage` 回当前连接的四段(今天 / 这 7 天 / 这个月 / 全部)和所有连接的合计。
- 失败的请求不记(和现在一样);本地判掉、没发请求的不记。

## 四、页面(插件抽屉 · 全局 ·「Decision 模型」)

### 4.1 游戏皮:中间

- **页头**:标题「Decision 模型」+「在用 / 没在用」;下面一行小字:上一条回复判了几句、多少 token、最慢几秒、几句没判成(原因)。
- **连接**:一行一条:当前的实心点、名字、格式小签(System One / Google / OpenAI)、测没测通的小圆点、右边「设为当前」。点一行在下面展开表单:名字、格式、地址(占位写官方地址)、key(密码框,已设置时写「已设置 · 填新的就换掉」)、模型名、「测试」「保存」「删除」。测试结果写在按钮旁边(「通了 · 0.31 秒」/ 对方回的英文原文)。列表底下「+ 新建」→ 模板菜单。
- **哪几路交给 Decision**:和现在一样一行一路,切换写「AI 写 | Decision」,带状态和去插件页的箭头。
- **常用**:带上一条回复、立绘和文字同步。
- **高级**:说话人门槛、两条队列、问法(原来高级里的「连接」挪到上面了)。

### 4.2 游戏皮:右边(宽度不变,352px)

- **按段测试**:按钮「用最新一条回复测」;一行汇总(几句、几次请求、几秒、多少 token、用的哪条连接);下面每句一张小卡:
  - 第一行:序号 + 句子(最多两行,多了截断)
  - 第二行:一排小签 —— 谁说的、表情(带把握,「微笑 0.74」)、场景、BGM、CG;没过门槛的变淡并写数字(「场景 食堂 0.42」);没判成的写原因
  - 没测过时:「<卡名>最新一条回复 · 交给 Decision 的:立绘 · 场景」
- **用量**:按段测试下面,四格是当前连接的;底下一行「所有连接合计」。

### 4.3 别处

- 调试台(非游戏皮)一列:连接 → 哪几路 → 常用 → 高级 → 按段测试 → 用量。
- 局内「模型」页底部那行:「Decision 模型 · <当前连接名>」+ 状态点,点了跳到这一页。
- 各插件页 Decision 模式下的指路行:「标签交给 Decision 模型(当前:<连接名>)→ 去设置」。

### 4.4 改名范围

只改界面上的字(页标题、切换按钮、提示 tips.ts、状态文字、局内检查器里的说法)。代码里的名字(`jev.ts`、`JevPage`、插件配置里的模式值 `jev`、`swipe_info.jev`、`/api/annotate`)不改,老存档和设置不用转换。

## 五、出错

- 超时(8 秒)、连不上、对方报错:这几句不标,页头写「N 句没判成(原因)」,原因 = 连接名 + 对方的英文原文。
- Google 内容拦截:同上,原因里能看到 `prohibited_content` 之类;不做自动备用,玩家自己把当前连接切到别家。
- OpenAI 单题拒答:只那一项不换。
- 当前连接没 key:和现在一样回 503「还没填 key」,指路到这一页。

## 六、测试

- 后端:三种格式各用假服务器测(正常、单选项、拒答、内容拦截、401 / 429 / 非 JSON / 超时);连接增删改、设当前、环境变量连接只读;老设置搬家(只有 Jev、Jev + Google、什么都没有);按连接记用量和合计;现有标注测试全过。
- 前端:连接列表的模型函数、按段测试小卡、界面文字里不再有「Jev 标」(连接名除外);tsc、vitest、build。
- 真接口:只测 Jev 官方(几道小题)。决策模型不走反代测(反代调决策模型有封号风险);Google、OpenAI、OpenRouter、阿里只测假服务器,要真测先问用户、只用官方付费 key。
- 测试版页面里浏览器点一遍(静音)。

## 七、上线顺序

1. 在 `review/pr9-gemini-decision` 上写,更新测试版(5175 / 8012,库副本),用户验收。
2. 验收后同一天:GitHub 上合并 PR #9 → 把我们的提交推到公开 main(按 publish/README.md 过滤);合进私有主线;同步台式机游戏;提醒发整合包。
3. 现在先在 PR #9 留言(说会合并、接下来改成连接列表),留言稿给用户看过再发。

## 八、不做

自动备用连接、图片输入、`noul` / `score` / `box` 题型、OpenAI 的缓存字段、Databricks 格式、按连接分别设问法。

## 九、没核实的

微软 Decision-1 的正式地址和鉴权;Google 的 `prompt_feedback.block_reason`(PR #9 处理了,官方文档没写,保留无害);OpenAI 拒答和报错的具体样子;Google / OpenAI 官方对自定义地址(中转)的支持 —— 中转能不能用以实测为准。
