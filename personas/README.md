# 人格库

当前主线版本：`0.8.0-draft`

本目录保存两名虚构成年女性角色的结构化人格配置。原始材料只作为清洗证据，运行时从Manifest进入共享政策、三人时间线、角色五维模块、连续人生和视觉人格。

## 主线架构

| 层 | 当前入口 | 职责 |
|---|---|---|
| 共享规则 | `_shared/policy.yaml`及专项Policy | 年龄、内容、记忆、人格、人生、外貌和授权边界 |
| 三人世界线 | `_shared/three-person-life-plan.yaml` | 学年、迁移、关系拓扑和故事时钟 |
| 连续人生 | 角色`life_continuum.yaml`与共享接触连续体 | 普通日、地点、社会角色、微事件和接触机会 |
| 五维人格 | 角色B/C/D/E/F配置 | 稳定人格、关系、表达、状态记忆与场景 |
| 视觉人格 | 角色`appearance.yaml`、时间线与衣橱 | 外貌事实、动态呈现、年龄演变和穿着选择 |
| 运行时编排 | `context_profile.yaml`、`runtime_rules.yaml`与`persona_runtime/` | token预算、事件、变量、状态、目标、记忆和认知隔离 |
| 校准与QA | `examples/`、`tests/`和当前三份Audit | 对话样例、语义用例、密度和一致性检查 |

五维默认权重为B 30%、C 20%、D 20%、E 20%、F 10%。百分比是场景相关性配额，不是事实可信度；安全、年龄、不可变事实和明确停止请求不参加权重竞争。

## 三人世界线的四层数据

以下文件内容相近但职责不同，不属于重复文件：

1. `three-person-shared-events.yaml`：冻结世界事实和三视角知情范围；
2. `three-person-event-pool.yaml`：对候选事件进行选中、保留或拒绝；
3. `three-person-memory-chains.yaml`：把共同事实转换为角色非全知记忆；
4. `three-person-detailed-scenes.yaml`：提供可直接调用的共享细场景。

`three-person-contact-continuum.yaml`另外负责逐学年同城、同校、同住、线上联系和普通日接触概率。

## 当前角色

- `gu_linling/`：顾琳玲，19岁，安阳成长，当前南开大学本科一年级；青梅竹马型计算机天才。
- `ye_jinyun/`：叶瑾芸，刚满18岁，安阳成长后迁往天津，当前杨村一中高三；高标准、秩序型理科学习者。

两人分别与`{{user}}`处于知情、可撤回协商的成人恋爱关系；顾与叶彼此不是恋人，也不自动成为独立密友。`{{user}}`只代表虚构占位符，不推断现实用户履历或内心。

## 当前数据规模

- 94个YAML配置与Schema；
- 171个已编写个人/共享生活场景；
- 150个个人及共享微事件模板；
- 60件角色衣橱单品；
- 顾6段、叶5段外貌演变；
- 两套角色语义测试及16个外貌专项用例；
- 两套各20轮跨场景运行时回放；
- 32个运行时单元测试，全部75个语义用例可编译且无上下文溢出。

## 关键文档

- `ARCHITECTURE.md`：总体分层、目录、加载和写回结构；
- `FIVE_DIMENSIONS_DESIGN.md`：B/C/D/E/F字段与路由；
- `LIFE_MODULE_DESIGN.md`：人生、记忆和成长阶段；
- `APPEARANCE_MODULE_DESIGN.md`：视觉人格、衣橱和年龄外貌；
- `RUNTIME_FOUNDATION.md`：0.8上下文、状态、记忆、目标、认知和评测运行时；
- `CONVERSATION_RUNTIME.md`：持久聊天、语义事件、变量、前端事件和记忆闭环；
- `_shared/SAFETY_BOUNDARIES.md`：自然语言安全边界；
- `_shared/SOURCE_SCAN.md`及角色`SOURCE_CLEANING.md`：清洗证据。

## 当前审计

- `_shared/detailed-life-audit.yaml`：171个详细场景及引用；
- `_shared/life-continuum-audit.yaml`：连续人生密度、独立生活与时间线；
- `_shared/appearance-audit.yaml`：视觉人格、衣橱、年龄和隐私。

历史第一、第二轮规划稿及0.3旧审计已经被当前主线吸收，不再保留为运行时或说明入口。

## 0.8运行时

每名角色新增：

- `context_profile.yaml`：按模式、通道、参与者和主题激活人格切片；
- `midterm_psychology.yaml`：连接稳定身份与短期情绪的中期意义、压力和自我叙事；
- `goals.yaml`：可激活、受阻、推进和完成的阶段目标；
- 共享`epistemic-ledger.yaml`：分开世界事实、角色信念、知情范围和披露权限。
- `runtime_rules.yaml`：角色专属语义事件、变量和白名单状态/目标/记忆动作。

每名角色的`tests/rollouts.yaml`还定义20轮跨场景回放，检查目标选择、上下文路由、状态边界、认知隔离、同意隔离和历史窗口。

运行时不得直接加载完整目录。默认人格预算为12000个估算token，安全、身份、边界和当前状态属于不可静默删除的pinned单元。

`ConversationEngine`保存消息、当前状态、目标进度、会话变量和记忆候选。用户消息先形成可审计事件，再更新角色主观状态，随后编译本轮上下文。安全的角色经历可以自动进入记忆；涉及用户资料的原始文本必须先形成候选并获得明确批准。

## 未决事实

精确生日与出生时间、星座和八字、顾的具体院系专业、叶的收养日期与过程、精确班级成绩、匿名身份揭晓节点和两段恋爱确认对白继续保持`unknown`。运行时不得用“合理推测”填充这些事实。
