# 聊天闭环与事件运行时

## 1. 定位

本项目的目标是模拟具有连续身份、主观评价、喜怒哀乐、目标和记忆的虚构人物，不兼容或导出任何酒馆人物卡格式。0.8解决的是“配置会被读取”到“聊天会留下后果”的运行断点，但不宣称角色具有意识或已经等同真人。

## 2. 单轮闭环

```mermaid
flowchart LR
    A["用户消息"] --> B["持久化消息"]
    B --> C["发布 user_message_received"]
    C --> D["角色关键词规则"]
    C --> E["可选语义事件分类"]
    D --> F["声明事件"]
    E --> F
    F --> G["角色专属主观评价"]
    G --> H["情绪 / 状态 / 变量 / 目标"]
    H --> I["上下文编译与记忆检索"]
    I --> J["模型回应"]
    J --> K["前端事件与记忆候选"]
    K --> L["持久化会话"]
```

关键顺序是先评价输入、再生成回答。角色遭遇计划冲突、选择权侵入、关系否定或获得具体支持时，本轮回答能够看见已经变化的情绪与目标，而不是回答结束后才机械记账。

## 3. 事件与语义理解

每名角色在`runtime_rules.yaml`中声明：

- 有限语义事件词表；
- 关键词兜底识别；
- 角色对事件的解释；
- 允许改变的状态轴和幅度；
- 变量与目标进度；
- 是否形成记忆候选。

可选`StructuredSemanticAnalyzer`用于识别不同自然语言表达，但它只能从角色事件词表中提议事件。模型不能提交状态分数、同意、人格事实或记忆；未知事件、低置信事件和附带的任意字段都会被丢弃。分析失败时记录`semantic_analysis_failed`并继续使用确定性规则。

## 4. 变量

`VariableStore`只接受预先声明的JSON值，分为：

| 作用域 | 生命周期 | 示例 |
|---|---|---|
| `session` | 当前会话 | 轮数、未解决紧张、最近模式与通道 |
| `persona` | 同一角色跨会话 | 修复次数、技术/学习动量、生活节奏、自主安全感 |
| `shared` | 多角色共享世界 | 预留给正式共享时钟与共同事件状态 |

变量具有类型、默认值、上下界和前端可见性。未声明变量不能写入；以`consent`、`permission`或`authorization`开头的变量被禁止。变量只影响角色表达和行动倾向，不创造同意、授权或身份事实。

## 5. 记忆闭环

记忆分为三类处理：

1. 作者记忆：人生文件中的既有记忆，只读；
2. 安全经历：例如真实发生并完成的关系修复，可以保留抽象事件摘要并自动写入；
3. 用户资料：例如“请记住我喜欢无糖咖啡”，先形成待批准候选，批准后才进入长期检索。

原始聊天记录是会话证据，不自动等于长期记忆。密码、验证码、证件、金融秘密和精确地址即使被明确要求记住也会被阻止。每条运行时记忆保留来源事件、来源消息、知情角色、置信度和生命周期，后续可以修订、撤回、替代或遗忘。

## 6. 跨会话连续性

角色状态、目标和已批准记忆按`persona`保存，因此新开聊天仍能承接之前的情绪余波、未完成目标与共同经历。原始消息、待批准记忆候选和同意状态按`session`隔离：新会话不会看见旧会话原文，也不会继承任何一次具体场景中的同意。

持久化采用两层文件：`runtime_data/sessions/<persona>/<session>.json`保存会话证据，`runtime_data/personas/<persona>/continuity.json`只保存允许跨会话延续的状态与目标。运行时记忆保存在角色自己的记忆文件中，并继续执行来源、知情范围与批准规则。

## 7. 前端事件契约

`EventBus`允许图形界面、日志器或可视化模块订阅特定事件或`*`通配事件。当前核心事件包括：

- `user_message_received`
- `state_changed` / `state_decayed`
- `variable_changed`
- `goal_changed`
- `memory_candidate_created`
- `memory_committed` / `memory_candidate_rejected`
- `turn_prepared`
- `assistant_message_generated`
- `turn_completed` / `turn_failed`
- `semantic_analysis_completed` / `semantic_analysis_failed`

事件只携带JSON可序列化数据。前端可以据此更新情绪标识、状态面板、记忆确认框或目标进度，无需把界面逻辑写入人格文件。

## 8. 命令行

离线运行一轮，只更新规则、状态和候选，不调用模型：

```powershell
python -m persona_runtime chat --persona gu_linling --session daily --message "请记住我喜欢无糖咖啡"
python -m persona_runtime session-show --persona gu_linling --session daily
```

批准或拒绝候选记忆：

```powershell
python -m persona_runtime memory-approve --persona gu_linling --session daily --candidate memcand-...
python -m persona_runtime memory-reject --persona gu_linling --session daily --candidate memcand-...
```

接入OpenAI-compatible接口，同时生成回答并启用语义事件分类：

```powershell
$env:PERSONA_API_KEY="..."
python -m persona_runtime chat --persona gu_linling --session daily --message "今天聊聊吧" --base-url https://example.com/v1 --model model-name --api-key-env PERSONA_API_KEY --analyze-events
```

运行数据默认保存在被Git忽略的`runtime_data/`中；评测报告保存在`eval_reports/`中。

## 9. 当前真人感边界

0.8已经具备：

- 同一事件被不同人物做不同评价；
- 情绪具有原因、对象、强度和随时间衰减；
- 关系冲突不会一轮后无痕消失；
- 目标会随真实互动推进并跨会话保存；
- 经批准的新记忆能够在后续对话中被召回；
- 前端可以实时观察内部状态变化。

仍未具备：

- 没有用户消息时的自主思考、行动和主动联系；
- 睡眠、饥饿、疲劳、经期、天气和日程等身体/环境驱动；
- 多种情绪同时存在、压抑、误归因和延迟反应；
- 睡眠式记忆巩固、长期信念形成和自传叙事重组；
- 50/100轮目标模型实测与真人盲评；
- 现实感知和真实社会关系。

因此0.8是“连续反应的人格运行时”，不是完整人类心智。下一阶段应优先增加自主需求—行动循环、时间/身体节律和记忆巩固，而不是继续堆叠静态人物字段。
