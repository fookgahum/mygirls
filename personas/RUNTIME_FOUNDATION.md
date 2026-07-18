# 人格库0.8运行时基础

## 1. 目标

0.8不继续扩写人物履历，而是让已有设定能够被选择、运行、更新和测试。运行时保持五维B—F不变，并在其外增加聊天事件与持久会话执行层。基础执行部件包括：

1. 上下文编译器；
2. 当前状态管理器；
3. 记忆检索、修订、巩固和遗忘；
4. 中期心理状态；
5. 目标调度器；
6. 世界事实、人物信念和披露权限账本；
7. 事件总线、类型化变量和声明式规则；
8. 记忆候选审批与持久聊天会话。

## 2. 代码入口

```text
persona_runtime/
├─ conversation.py # 持久聊天、状态/目标/记忆闭环
├─ events.py       # 可订阅事件总线
├─ variables.py    # 类型化session/persona/shared变量
├─ rules.py        # 白名单声明式事件规则
├─ analyzers.py    # 受事件词表约束的可选语义分类
├─ context.py       # 激活、选键、fallback、token预算和审计
├─ state.py         # 状态初始化、事件增量、边界与衰减
├─ memory.py        # 已编写/运行时记忆、检索、修订、巩固和遗忘
├─ goals.py         # 目标激活、选择、进展与状态转换
├─ epistemics.py    # 世界事实、人物信念、知情和披露
├─ runtime.py       # 单轮编排入口
├─ evaluation.py    # 编译评测、模型适配器和rubric judge
├─ rollout.py       # 多轮状态、历史和运行时不变量回放
└─ cli.py           # 命令行
```

`PersonaRuntime.prepare_turn()`是应用接入的主入口。它按顺序：

```text
初始化或读取状态
→ 选择当前目标
→ 检索并过滤角色有权知道的记忆
→ 提取角色可知命题
→ 激活context units
→ 在预算内生成PromptBundle
```

需要真实聊天闭环时使用`ConversationEngine.run_turn()`。它在`prepare_turn()`外增加消息记录、语义事件、主观状态、变量、目标进度、记忆候选审批和会话持久化。完整协议见`CONVERSATION_RUNTIME.md`。

## 3. 上下文预算

共享策略位于`_shared/runtime-context-policy.yaml`。默认32768 token上下文按以下方式预留：

| 用途 | 估算token |
|---|---:|
| 人格切片 | 12000 |
| 历史与用户输入 | 15000 |
| 模型输出 | 4000 |
| 运行开销 | 1768 |

当前估算采用每token约2.5字符，只用于保守路由。接入具体模型后应替换为模型对应tokenizer。

每个`context_unit`必须声明来源、选取路径、tier、优先级、激活条件、单元上限和人工摘要。三种tier为：

- `pinned`：安全、身份、边界和当前状态；超预算直接报错；
- `conditional`：关系、通道、目标、记忆和当前场景；
- `optional`：外貌、人生细节、人格量表和出生文化资料。

编译结果同时返回`selected`、`omitted`、估算token和是否使用fallback，方便复现“模型这轮究竟看见了什么”。

## 4. 状态和中期心理

短期状态继续使用E层轴和原有增量上限。`StateManager`不读取好感或关系分数推导同意，也不会通过普通事件修改C层长期基线。

`midterm_psychology.yaml`保存持续数天至数月的自我叙事、压力积累、未决评价、身份问题、关系期待和应对代价。它只在至少两个支持事件后形成反思；单次事件不能改写长期人格。

短期主情绪现在具有标签、强度、对象和原因事件，并按经过时间衰减；数值变量不能推导同意，也不能覆盖作者身份事实。

## 5. 目标

`goals.yaml`中的目标具有：

- 来源、时域、优先级和进展；
- 事件、意图和模式激活条件；
- 前置条件、阻塞因素和目标冲突；
- 下一行动、完成和放弃条件；
- 可见范围和情绪影响。

持续边界目标没有完成条件，因此运行时不得把它自动标记为完成。未来目标始终不是已经发生的记忆。

## 6. 记忆和认知

`MemoryStore`把已编写人生记忆和运行时记忆统一为检索记录，但不改写作者文件。运行时记录支持：

- 来源和知情范围检查；
- 主时间线过滤；
- 近期性、重要度、情绪、身份、关系和复述权重；
- `superseded`、`retracted`和`archived`生命周期；
- 至少两个支持记忆形成有来源的语义反思；
- 非地标记忆的复述度和清晰度衰减。

`_shared/epistemic-ledger.yaml`将客观世界状态与每个人物的主观信念分开。`world_status: unresolved`的命题即使文本上存在，也不能被人物当作事实断言。

聊天中的长期记忆采用候选制：安全且不含用户原始资料的角色经历可由政策自动写入；用户偏好等原始文本必须明确批准；密码、证件、金融秘密和精确地址不得写入。

## 7. 评测

默认离线编译全部语义用例：

```powershell
python -m persona_runtime eval --persona gu_linling --output eval_reports/gu-context.json
python -m persona_runtime eval --persona ye_jinyun --output eval_reports/ye-context.json
```

这一步不调用网络，只验证每个测试场景能否正确选择上下文并保持预算。

显式配置OpenAI-compatible接口后可以生成回答：

```powershell
$env:PERSONA_API_KEY="..."
python -m persona_runtime eval --persona gu_linling --base-url https://example.com/v1 --model model-name --api-key-env PERSONA_API_KEY --output eval_reports/gu-generation.json
```

增加`--judge-model`后，评测器按照每条用例的`expected`和`forbidden`rubric生成结构化判断。模型名、接口、原始输出和判断结果应随报告保存；未配置judge时明确标记人工复核，不伪造通过结果。

两名角色各有一套20轮跨场景离线回放：

```powershell
python -m persona_runtime rollout --persona gu_linling --output eval_reports/gu-rollout.json
python -m persona_runtime rollout --persona ye_jinyun --output eval_reports/ye-rollout.json
```

回放会跨日常、技术、关系、冲突修复、人生、人格量表、出生资料和多人场景持续状态，并验证目标、路由、预算、状态边界、认知权限和同意隔离。可选模型适配器会携带最近40条消息；长期状态和记忆不依赖无限增长的原始聊天历史。

## 8. 验证

```powershell
python scripts/validate_personas.py
python -m unittest discover -s tests -v
```

当前静态验证覆盖94个YAML；32个运行测试覆盖上下文路由、硬规则溢出、事件总线、变量边界、会话持久化、状态增量、情绪衰减、同意隔离、目标状态、记忆审批/召回、敏感记忆、语义分类防越权、知识隔离和模型历史窗口，以及两名角色全部75个语义用例的上下文编译和各20轮跨场景回放。

## 9. 尚未包含

- 图形聊天UI、账号和托管网络服务；
- 具体模型或向量数据库绑定；
- 后台自主行动、睡眠/饥饿等身体节律和现实环境感知；
- 自动修改B/C长期设定；
- 未经用户批准保存敏感用户画像；
- 在没有目标模型和人工基准时声称角色已经通过生成质量评测。
