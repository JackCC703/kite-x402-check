# Kite x402 Check

为接入 Kite 生态的开发者做一个 x402 支付流程回归工具。第一版只在本机模拟，不连接钱包，不签名，不广播交易，没有真实支付或测试网集成。模拟 demo 的收款与代币地址都是占位符；下文 Hono 集成使用固定版本中的测试网代币地址和占位收款地址。

## 运行

Python 3.10+，无需安装第三方包。从本目录运行：

```sh
python3 x402_check.py demo
python3 -m unittest -v
```

演示请求同一个本地付费接口三次：无凭证返回 `402`；模拟凭证不匹配仍返回 `402`；本地模拟凭证正确后返回 `200`。客户端检查报价对应请求的资源、网络、金额格式、资产和收款地址。Kite EVM 报价金额须是 1 至 2^256−1 的规范十进制整数串；78 位数字也可能超出 uint256 范围。该上限与固定版本 [Hono 原子金额检查](https://github.com/BrKDDD/kite-x402-hono/blob/0e56ec24ac58aad3256f92fbb45a168f65a1355a/src/amount.ts) 一致，不代表可用余额或实际支付能力。金额以代币最小单位记录，不当作 USDC 或 KITE 的显示金额。模拟凭证只由同一进程中的本地服务器识别，不是 EVM 签名。该服务器不能用于生产收款。

## 与 Kite 的关系及下一步

- 使用 [Kite 官方网络资料](https://docs.gokite.ai/kite-chain/1-getting-started/network-information) 的测试网 Chain ID 2368 和 [x402 V2](https://x402.org/x402-v2-launch/) 的 HTTP 头约定。此处仅测试本地协议交互，不代表任何 Kite facilitator 已支持在该网络实付。
- 与活动指定 [Kite x402 Hono](https://github.com/BrKDDD/kite-x402-hono) 的网关集成可按下节复现，仅验证报价，不代表链上结果。
- 提交前请自己运行 demo 和测试、读懂检查逻辑。这是可审阅的原型，不是活动提交件。

## 用指定仓库实跑报价比对（无需签名）

`hono_check.py` 比对 `/.well-known/x402` 和 `/v1/echo` 的真实网关响应。它会核对 6 个字段、精确换算代币最小单位，并以非零退出码报告偏差，适合放进 CI。与网关内置的单端点探针不同，这里把**公开报价与支付挑战是否一致**作为一个回归契约，而不是检测 RPC 是否在线。

实跑基准：[Kite x402 Hono 0e56ec2](https://github.com/BrKDDD/kite-x402-hono/commit/0e56ec24ac58aad3256f92fbb45a168f65a1355a)。网关用真实 Hono 与 x402 中间件，facilitator 使用只返回支持能力的本地替身，验证、结算和上游请求都不会成功；该路径只取发起支付前的报价。

```sh
git clone https://github.com/BrKDDD/kite-x402-hono.git
git -C kite-x402-hono checkout 0e56ec24ac58aad3256f92fbb45a168f65a1355a
(cd kite-x402-hono && npm ci --ignore-scripts && npm run build)
node hono_fixture.mjs kite-x402-hono/dist/index.js --check --report hono-report.json \
  --expect-token-units 0.001 \
  --expect-asset 0x38129cf4CE5E183eFF248F42A7D345Bb1B47621A \
  --expect-pay-to 0x1111111111111111111111111111111111111111
```

一条命令会在回环地址上启动网关、运行 Python 检查并关闭网关；失败时退出码非零，不会写出新的成功报告。HTTP 响应若在声明的 Content-Length 或分块编码结束之前截断，即使已读到的 JSON 恰好完整，也会拒绝此次报价。该本地探针仅支持单一十进制 Content-Length、单一 chunked 或连接关闭定界；重复长度、非法长度、同时声明长度和传输编码、其他传输编码均会失败，避免不一致的 HTTP 定界被解析为正常报价。发现接口 JSON 或支付挑战头的 JSON 中出现重复成员（包括嵌套对象中的重复金额）时同样失败，避免不同解析器选取不同字段值。若只想调试网关，省略 `--check --report hono-report.json`，再将打印的端口传给 `python3 hono_check.py PORT`。

即使两个端点一致，它们也可能一起返回配错的价格。CI 可用可选参数 `--expect-token-units 0.001` 锁定预期报价（代币单位，不是美元），同理，`--expect-asset` 和 `--expect-pay-to` 可锁定独立提供的预期代币与收款地址（EVM 地址按字节比较，不区分十六进制大小写）；报告也记录实际比对的地址。上述地址分别源自固定 Hono 版本的 `src/networks.ts` 测试网配置和本地 fixture 的占位收款地址，不用于付款。任意预期值不一致时检查失败且不生成新报告。报告先完整写入同目录临时文件，再替换目标。检查或写入失败会保留上一次的报告；CI 应先确认本次退出码为 0，再读取文件，不要将旧报告当作本次结果。

### 从干净环境跑全套测试

```sh
bash scripts/verify-hono.sh
```

需要 Bash、Git、Python 3.10+、Node.js 和 npm（本次实测 Node.js 24、npm 11），并能访问 GitHub 与 npm registry。脚本在临时目录拉取并核对固定 Hono 提交，用锁文件安装依赖、构建，然后执行完整测试（包括真实 Hono 的正常报价、报价偏差和报告路径错误）。构建或测试失败都会返回非零退出码，临时目录会清理，不修改仓库里自带的报告。

只跑离线单元测试用 `python3 -m unittest -v`，此时会明确跳过真实 Hono 的测试。已有对应构建产物时，可用 `KITE_HONO_DIST=/绝对路径/dist/index.js python3 -m unittest -v`。

已随包附上实跑报告：发现接口 HTTP 200，报价 HTTP 402，六个字段一致，Kite 测试网报价 `0.001 pieUSD`。这是可重复的网关集成证据，不是链上付款或生产验证。
