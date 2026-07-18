# mygirls persona library

这是一个以YAML为核心、Markdown为说明与校准材料的人格库。目前包含顾琳玲和叶瑾芸两名虚构成年女性角色，以及她们与`{{user}}`的联合人生时间线。

当前主线版本：`0.8.0-draft`

## 入口

- [人格库总览](personas/README.md)
- [总体架构](personas/ARCHITECTURE.md)
- [五维人格设计](personas/FIVE_DIMENSIONS_DESIGN.md)
- [人生模块设计](personas/LIFE_MODULE_DESIGN.md)
- [外貌模块设计](personas/APPEARANCE_MODULE_DESIGN.md)
- [0.8运行时基础](personas/RUNTIME_FOUNDATION.md)
- [聊天闭环与事件运行时](personas/CONVERSATION_RUNTIME.md)
- [顾琳玲Manifest](personas/gu_linling/manifest.yaml)
- [叶瑾芸Manifest](personas/ye_jinyun/manifest.yaml)

## 运行主线

每个角色通过`manifest.yaml`和`context_profile.yaml`编译：

1. 共享安全、年龄、内容、记忆、人格、人生和外貌政策；
2. 三人共同时间线、事件池、详细场景和非全知记忆链；
3. 角色规范事实与专属边界；
4. 外貌、年龄演变和衣橱；
5. B角色本体、C关系、D表达行为、E状态记忆、F场景五个模块；
6. 中期心理、当前目标、认知账本和相关记忆；
7. 聊天事件、主观评价、变量、状态、目标和记忆候选闭环；
8. 一致性、安全、知情范围和写回检查。

仓库包含结构化人格配置、上下文编译器、持久聊天会话、事件与变量系统、状态与记忆运行时、目标和认知管理器，以及模型无关评测入口；不包含图形聊天界面或托管模型服务。

## 运行时示例

```powershell
python -m persona_runtime compile --persona gu_linling --prompt "帮我检查代码" --mode technical_collaboration --channel text --topic programming --audit
python -m persona_runtime eval --persona ye_jinyun --output eval_reports/ye-context.json
python -m persona_runtime rollout --persona gu_linling --output eval_reports/gu-rollout.json
python -m persona_runtime chat --persona gu_linling --session daily --message "今天有点累，慢慢聊。"
python -m persona_runtime session-show --persona gu_linling --session daily
```

`eval`默认只编译全部测试上下文，不访问网络。只有显式提供`--base-url`、`--model`和API密钥环境变量时才调用兼容接口。

## 校验

```powershell
python -m pip install -r requirements.txt
python scripts/validate_personas.py
python -m unittest discover -s tests -v
```

校验覆盖94个YAML、文件引用、Manifest版本、五维权重、ID唯一性、外貌年龄闸门、上下文预算、目标、中期心理、认知账本、事件规则、变量、回放结构和审计状态；32个运行时单元测试另行验证路由、会话持久化、情绪状态、记忆审批与召回、目标、语义事件防越权、知识隔离和多轮稳定性。
