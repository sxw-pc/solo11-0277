# 服务发现端点代际与缓存有效性庭

这是面向云原生平台团队的离线 Service 发现控制面模拟器。它分别保存服务身份与所有权、EndpointSlice 成员和健康、客户端解析答案与 TTL。服务重建、端点排空和迟到健康证据会跨模块改变已有解析结论；所有输入与决定都保存在 SQLite 中，可重放核对。

使用 Python 3.11+ 标准库，无网络和凭据依赖。在仓库根目录运行：

```bash
python -m cloudcourt demo --db demo.sqlite
python -m cloudcourt replay --db demo.sqlite
python -m unittest discover -s tests -v
```

三个子系统也可独立执行，如 `python -m cloudcourt identity --db state.sqlite --fixture fixtures/identity-normal.json`。端点和解析入口同理。每个入口提供 normal 与 failure fixture；完整演示按服务身份、端点成员、解析承诺顺序运行。`report` 命令展示事件与裁决。

状态表包括 services、service_revisions、service_owners、slices、endpoint_members、health_receipts、answer_sets、client_pins、lookup_receipts。事件 ID 保证重复输入幂等，异内容冲突拒绝，SQLite IMMEDIATE 事务保证部分失败不提交。离线样例不连接 Kubernetes、真实 DNS 或客户端。案例重点是服务与端点代际、健康时序以及已签发答案之间的因果关系。

## 合成延期引导台

`cloudcourt/deferred_boot.py` 与 `tools/deferred_boot.py` 在同一依赖环（A、B 读 m，m 读 A、B）上演示冷启动工单。`plan` 在具名介质与本案额度内搜索全组确能启动的序列（最多六进程、每个至多三个依赖、每种介质绑定具名完整内容），`boot` 编出工单并执行；`run` 与 `fixed_current` 保留手填冷启序列和"挑第一个获准引导对象"的常规入口。在线启动必须经原生 resolver 取得已发布答案，介质启动消耗一件具名介质；整组失败回滚至冷机，已读启动字写入持久冷启回执并保持不变，`verify` 可按实际介质与原生 answer_sets 核对。重复同工单重开返回 `already-booted`，回执不被改写。

```bash
python -B -m tools.deferred_boot
```
