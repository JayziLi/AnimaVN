# 第三种接口类型「Gemini」

状态：已实现（2026-11-10）

## 为什么

「OpenAI 兼容」只统一了怎么发消息。想多久、思考从哪儿回来，各家写法不一样。连接上的「思考」五档（[2026-09-26 的设计](2026-09-26-connection-thinking-design.md)）翻译成的是 DeepSeek / Kimi / GLM 那一种写法，Gemini 不认：

- 关（`thinking: {type: disabled}`）→ 400 `Unknown name "thinking": Cannot find field.`
- 最大（`reasoning_effort: max`）→ 400 `Valid values are: high, low, medium, minimal, none`
- 思考默认不发下来。在 OpenAI 兼容接口上多带一句 `extra_body.google.thinking_config.include_thoughts` 才给，而且夹在正文里用 `<thought>` 包着；带了它就不能再带 `reasoning_effort`
- 中转站（teamorouter）的 OpenAI 格式：设了 low 会把英文思考当正文发下来，没有标记，剥不掉

Gemini 自己的原生协议里这两件事都干净：深浅有专门的字段，思考是单独标记的一段。中转站的原生格式也一样（teamorouter 实测通）。所以照 Anthropic 的做法，给它单独一种接口类型，自己翻译档位、自己读思考。SillyTavern 也是这么做的（Google AI Studio 是单独一个来源，走原生协议）。

## 已定的决定

| 项 | 决定 |
|---|---|
| 类型 | `api_type = "gemini"`，界面上叫「Gemini」。和「OpenAI 兼容」「Anthropic」并列，用户自己选，不按地址猜 |
| 档位 | 界面还是那五档，翻译见下表。「高」对 medium：high 实测一道难题想了 6 分钟，视觉小说里没法用 |
| 思考 | 除了「关」，每次都要（`includeThoughts: true`），走现成的思维链显示。思考摘要是英文的，不翻 |
| OpenAI 兼容那套 | 不动。Gemini 的兼容地址照旧能用（思考选默认 / 低 / 高），只是看不到思考 |
| 型号不认某一档 | 和以前一样：上游的报错原样显示，改回「默认」就好 |
| 内容过滤（safetySettings） | 不带，用服务默认值 |
| 采样参数、回复长度 | 不带，和另外两种类型一样 |

## 档位怎么翻译（`AnimaBackend/app/llm/thinking.py` 的 `gemini_params`）

返回的就是 `generationConfig.thinkingConfig` 的内容。

| 档位 | thinkingConfig |
|---|---|
| 默认 | `{"includeThoughts": true}` |
| 关 | `{"thinkingBudget": 0}` |
| 低 | `{"includeThoughts": true, "thinkingLevel": "low"}` |
| 高 | `{"includeThoughts": true, "thinkingLevel": "medium"}` |
| 最大 | `{"includeThoughts": true, "thinkingLevel": "high"}` |

## 协议（`AnimaBackend/app/llm/gemini_provider.py`，新文件）

不装 Google 的 SDK，直接用 `make_http_client()` 的 httpx 客户端发请求（代理、证书和另外两种类型同一套）。超时 `httpx.Timeout(600.0, connect=10.0)`。

**地址**：留空 = `https://generativelanguage.googleapis.com/v1beta`。填了就用填的（去掉结尾的 `/`）；结尾是 `/openai` 的去掉这一段 —— 老的兼容地址只改类型就能用。中转站填到版本号为止，比如 `https://api.teamorouter.com/v1beta`。

**认证**：请求头 `x-goog-api-key: <key>`。地址不是 Google 自己的域名（`…googleapis.com`）时再多带一个 `Authorization: Bearer <key>`：teamorouter 的聊天接口认前一个，模型列表接口却只认后一个（只带前一个回 401 `Missing auth credential`）。Google 自己不能两个都带，收到 `Bearer <API key>` 会回 401 `API keys are not supported by this API. Expected OAuth2 access token`。

**模型名**：开头的 `models/` 去掉再拼进地址。

| 用途 | 请求 |
|---|---|
| 流式 | `POST {地址}/models/{模型}:streamGenerateContent?alt=sse` |
| 非流式 | `POST {地址}/models/{模型}:generateContent` |
| 模型列表 | `GET {地址}/models?pageSize=1000`，有 `nextPageToken` 就接着翻（最多 5 页） |

**请求体**

```json
{
  "systemInstruction": {"parts": [{"text": "…"}]},
  "contents": [
    {"role": "user", "parts": [{"text": "…"}]},
    {"role": "model", "parts": [{"text": "…"}]}
  ],
  "generationConfig": {"thinkingConfig": {"includeThoughts": true}}
}
```

**消息怎么转**（顺序照下面来；和 SillyTavern 的 `convertGooglePrompt` 一个思路）

1. 内容是空的或只有空白的消息丢掉（Gemini 不收空文本）
2. 开头连续的 system 消息 → `systemInstruction`，多条用空一行（`\n\n`）接起来
3. 后面再出现的 system 消息 → 当 user 回合（位置不动，深度注入的块才不会跑到开头）
4. assistant → `model`，user → `user`；`name` 字段不用
5. 相邻两条同一个角色的并成一个回合，文字用空一行接起来
6. 转完一个回合都没有（只有 system）→ 把 system 的文字当一个 user 回合发，不带 `systemInstruction`

**读回复**：流式是 SSE，每个 `data:` 一段 JSON。只看 `candidates[0].content.parts`：带 `"thought": true` 的 `text` 是思考（`StreamChunk.reasoning`），不带的 `text` 是正文（`StreamChunk.text`），没有 `text` 的段（只有 `thoughtSignature`）跳过。非流式把不是思考的 `text` 接起来返回。

**没有正文时**（流式在结束后判断，非流式在返回前判断；有正文就不管）

- 有 `promptFeedback.blockReason` → `LLMError("Prompt blocked: <blockReason>")`
- 否则最后的 `finishReason` 有、而且不是 `STOP` → `LLMError("No text returned: finishReason <finishReason>")`。`MAX_TOKENS` 也算：思考算在输出额度里，额度被思考用光时一个字正文都没有
- 其余情况照常结束（空回复）

**模型列表**：官方回 `{"models": [{"name": "models/…", "supportedGenerationMethods": […]}]}`。有 `supportedGenerationMethods` 的只留里面有 `generateContent` 的，名字去掉 `models/`。中转站如果回的是 OpenAI 样子的 `{"data": [{"id": "…"}]}`，就取 `id`。

**报错**（只写上游原话和事实，不写建议，和另外两种类型一样）

| 情况 | 文字 |
|---|---|
| 状态码不是 200 | `status_message(状态码, 回的内容)`，内容能解析成 JSON 就给 JSON，不然给纯文本。例：`400 Bad Request: Budget 0 is invalid. This model only works in thinking mode.` |
| 回的是网页（3xx、`content-type` 是 `text/html`、或内容以 `<` 开头） | `Got a web page instead of an API response from {地址} (HTTP {状态码})`，`explained=True` |
| 超时 | `Request to {地址} timed out`，`explained=True` |
| 连不上 | `Cannot connect to {地址}: {原因}`，`explained=True` |

超时和连不上要 `explained=True`：`api/connections.py` 的 `_raw_detail` 不是 explained 时会改用底层异常的文字，而 httpx 的超时异常文字常常是空的。

流式里，开始出字之前的错误必须在第一次取数据时就抛出来（`api/debug.py` 靠这个回一个正常的 502）。

## 实测（2026-11-10，官方接口，原生协议）

carbon，一道难题（写藏字绝句）：

| thinkingConfig | 多久出正文 | 思考 token |
|---|---|---|
| `thinkingBudget: 0` | 5 秒 | 0 |
| `thinkingLevel: low` | 5 秒 | 0 |
| `thinkingLevel: medium` | 58 秒 | 4139 |
| `thinkingLevel: high` | 355 秒 | 26190 |
| 只有 `includeThoughts` | 39–109 秒 | 1922–6657 |

要了思考以后第一段思考 6–14 秒到。`thinkingLevel: minimal` carbon 不支持。

只带 `includeThoughts: true`（「默认」档的写法）在 carbon、argon、3.1 pro preview、3.1 flash-lite、gemma-4-31b-it 上都通。各型号对「关」和深浅的态度不一样，都回清楚的 400：

| 型号 | 关（budget 0） | low / high |
|---|---|---|
| gemini-4-carbon、gemini-4-argon、gemini-3.1-flash-lite | 认 | 认 |
| gemini-3.1-pro-preview | `Budget 0 is invalid. This model only works in thinking mode.` | 认 |
| gemma-4-31b-it | `Thinking budget is not supported for this model.` | low 不认（`Thinking level is not supported for this model.`），high 认 |

teamorouter 的原生格式（`https://api.teamorouter.com/v1beta`，只带 `x-goog-api-key`）：通，思考标得干净；它的 budget 0 没生效（照样思考了 161 token）。

## 改哪些地方

后端（`AnimaBackend/`）

- `app/llm/gemini_provider.py`：新文件，`GeminiProvider(api_key, base_url=None, thinking=None)`，实现 `complete` / `stream` / `list_models`
- `app/llm/thinking.py`：加 `gemini_params`，文件头的说明补一句
- `app/llm/registry.py`：`API_TYPES` 加 `"gemini"`；`provider_for` 认它；没有 key 时和 Anthropic 一样报 `Connection '<名字>' has no API key`
- `app/schemas.py`：`ApiType` 加 `"gemini"`
- `app/models.py`：`api_type` 那行注释补上
- 不用改库：`api_type` 本来就是字符串列

前端（`frontend/src/debug/`）

- `lib/api.ts`：`ApiType` 加 `'gemini'`
- `components/connections/connModel.ts`：`TYPE_NAME` 加 `gemini: 'Gemini'`；`BASE_URL_HINTS` 加 `gemini: '留空使用官方 API · 中转站填到 /v1beta'`；`TIPS.think` 结尾加一句「Gemini 类型的 低 / 高 / 最大 是它的 low / medium / high,pro 系关不掉思考。」
- `components/ConnectionsDrawer.tsx`、`components/connections/ConnectionsGame.tsx`：类型下拉在 Anthropic 后面加 `<option value="gemini">Gemini</option>`
- `DebugApp.tsx`、`plugins/imagegen/ConnPage.tsx`：各自的 `API_TYPE_LABEL` 加 `gemini: 'Gemini'`
- 组装提示词时的 `lastUserTurn` 不动（只有 Anthropic 是 true）

文档

- `README.md` 讲类型的两处各补一句 Gemini（见实现时的原文）
- `2026-09-26-connection-thinking-design.md` 的翻译表下面加一行指到这份文档

## 测试

后端新文件 `tests/test_gemini_provider.py`，写法照 `tests/test_anthropic_provider.py`（`httpx.MockTransport` + 把 `app.llm.gemini_provider.make_http_client` 换掉），至少盖住：

- 档位翻译：五档各自的 `thinkingConfig`
- 地址：留空用官方；结尾的 `/` 和 `/openai` 去掉；模型名的 `models/` 去掉；流式和非流式各自的路径；请求头带 `x-goog-api-key`
- 消息转换：上面 6 条规则各一个例子
- 流式：思考段和正文段分到两个通道；只有 `thoughtSignature` 的段不出东西
- 非流式：只返回正文
- 没有正文：`blockReason`、不正常的 `finishReason`、正常的空回复
- 模型列表：官方样子（过滤 + 去前缀 + 翻页）、OpenAI 样子
- 报错：400 带上游原话、网页、超时、连不上；流式的 400 在第一次取数据时抛出

`tests/test_llm_registry.py` 补 gemini：选对 provider、思考档位传进去、没 key 报错。

前端 `connModel.test.ts` 补 `connSub({ api_type: 'gemini', … })`。

真接口验收（主对话做，不进自动测试）：官方接口上 carbon 流式能看到思考、关 / 低各发一次、拉模型列表、故意选一个关不掉思考的型号看报错；teamorouter 原生格式发一次。
