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

## watchdog 逐拍复原试验架

`cloudcourt/watchdog_meter.py` 按真实逐拍顺序重演缺拍累计、连续缺拍驻闸与指定拍复归（复归当拍无脉冲不恢复供电）。`cloudcourt/watchdog_cycle.py` 校验各计量窗原覆盖范围的累计读数，把同一条实体脉冲带完整走过实体规则后才允许替换冷库旧带。`current` 只按计数底单拟合；`solve` 依据计数底单与获准回放接点自动求出一份可运行逐拍带（限二十拍、八个交叠单窗、两条复归许可，最低拍优先）；`issue` 让自动求得的带接受与手填带相同的实体验收与冷开确认。任一条件不通过，旧带逐字不动。

```bash
python -B -m tools.watchdog_cycle
```
