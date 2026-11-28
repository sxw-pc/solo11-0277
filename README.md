# 服务发现端点代际与缓存有效性庭

这是面向云原生平台团队的离线 Service 发现控制面模拟器。它分别保存服务身份与所有权、EndpointSlice 成员和健康、客户端解析答案与 TTL。服务重建、端点排空和迟到健康证据会跨模块改变已有解析结论；所有输入与决定都保存在 SQLite 中，可重放核对。

使用 Python 3.11+ 标准库，无网络和凭据依赖。在仓库根目录运行：

```bash
python -m cloudcourt demo --db demo.sqlite
python -m cloudcourt replay --db demo.sqlite
python -m unittest discover -s tests -v
```

三个子系统也可独立执行，如 `python -m cloudcourt identity --db state.sqlite --fixture fixtures/identity-normal.json`。端点和解析入口同理。每个入口提供 normal 与 failure fixture；完整演示按服务身份、端点成员、解析承诺顺序运行。`report` 命令展示事件与裁决。

## 有序缓存答案签发

`cloudcourt.dial_cache` 在合成拨号机上核验「谁从第几槽开始拨、能到哪个地址」，为 checkout 的 `carry`、`fresh` 两类工单签发有序答案。客户端 X 从第一槽、Y 从第二槽开始，失败后沿同一清单环绕；同一地址最多拨一次，落在第 4 拍不算成功，正常、east 停、west 停三档全部实际可达才可签发。

```bash
python -m cloudcourt signed --db state.sqlite authorize --contract fresh --at 10 --expires 100 --event-id a1
python -m cloudcourt signed --db state.sqlite issue --contract fresh --at 10 --expires 100 --event-id i1
python -m cloudcourt signed --db state.sqlite readback --contract fresh --at 12 --event-id r1
```

`issue` 会重新读取实际发布身份、服务代次、有效权属、拨号事实与端点集合，按「先最短、再按地址清单编号」择首并记入事务；核验失败不会替换已签答案。`carry` 固定前缀 `a,b`、最多三槽且 X/Y 各最多拨 2/3 次；`fresh` 最多两槽、各最多拨 2 次。`readback` 每次重新校验签名、清单和 TTL，事件重放可复现原裁决。


状态表包括 services、service_revisions、service_owners、slices、endpoint_members、health_receipts、answer_sets、client_pins、lookup_receipts。事件 ID 保证重复输入幂等，异内容冲突拒绝，SQLite IMMEDIATE 事务保证部分失败不提交。离线样例不连接 Kubernetes、真实 DNS 或客户端。案例重点是服务与端点代际、健康时序以及已签发答案之间的因果关系。
