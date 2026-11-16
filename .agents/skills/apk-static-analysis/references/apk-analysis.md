# APK 能力分析

## 分析范围

复用已有 APK 和反编译结果，记录 Package、版本、来源及范围。
先用 `download_apk` 确认归档版本，再按 APK 摘要复用本地反编译产物；
约定见 [jadx.md](jadx.md)。
优先回答用户当前问题；可以顺带扫描相关接入线索，不扩展成完整合作报告。

## Deeplink 入口

从 Manifest 的 Activity 和 activity-alias 查找
scheme、host、path 及对应入口。

尽量完整盘点 Manifest 中可识别的外部 Deeplink 入口。
每个入口记录 scheme、host、path、接收组件、exported、权限、启用状态和 Intent 匹配条件。
同一入口包含多个 data 规则时，按实际组合关系整理，不随意拼接成不存在的 URI。

确认入口实际可导出，并记录权限、启用状态和 Intent 匹配条件。
exported 未显式声明时，结合目标 SDK 与平台规则确认实际导出状态，不一律当作 false。
exported=false 的组件不能直接作为普通外部调用入口；
内部页面仍可能经由可导出的 Router 到达，需要追踪链路。
Manifest 声明不代表全部路由。动态注册、服务端配置、第三方路由框架或反编译缺失导致无法穷尽时，说明实际检查范围和限制。

## 参数与目标动作

入口尽量盘全，但不要求深入追踪每个入口的全部参数。
只深入分析以下两类入口：

1. **用户明确指定**：合作方已给链接、用户点名要查的 URI，或当前产品场景绑定的目标动作。
2. **高价值入口**：与核心业务动作直接相关、能承载必须参数的 Deeplink；其余入口记录基本信息并标记「已发现，参数未展开」。

沿选定入口追踪 Router、URI 解析和 Intent Extra 读取，
自行寻找参数名称、含义、必选条件，以及目标页面或动作。

代码明确证明的内容标为已确认。
根据命名、调用关系或已有资料判断的页面用途标为推测，不把推测写成已跳通。

在待分析入口内，按高价值排序：优先核心业务动作，其次是辅助页面，最后是首页等泛入口。
例如支付 App 优先转账或付款，外卖 App 优先下单及订单追踪；
结合该 App 的业务与用户诉求说明排序理由。
有产品场景时，从场景反推必须参数，再检查选定入口是否满足；
已给链接不足时，只在高价值或场景相关范围内继续寻找其他路由。
涉及合作场景拆解与飞书方案时，改用 `cooperation-research` 及其场景参考。
未纳入深入分析范围的 Deeplink 仍保留在入口清单中，标记「已发现，参数未展开」，不默认补全参数表。

## 通知能力与友商线索

结合 App 业务检查 Live Update、进度通知、Widget 及友商/OEM SDK 的组件、初始化和实际调用线索。

Live Update 等能力可以作为灵动岛合作机会，
能否复用需对照传音接入文档及 ROM 条件，不直接认定能够上岛。

针对代码线索查询厂商官方文档，解释能力用途。
区分 SDK 存在、实际调用和运行时启用，不仅凭包名确认接入。
Widget 核实组件声明、配置及实现，不从原子化 SDK 名称推导存在 Widget。

## 输出

先输出 Deeplink 入口清单，包含 URI 规则、接收组件、导出状态、限制条件和分析深度。
**每条都要带一个「推测跳转界面」**（中文业务含义，结合 scheme/host/path 与 App 功能
判断，可不精准但必须有），并在给用户的说明里明确这是推测、依据是什么。
禁止把路径英文原样写成「xxx 相关页面」。
再整理已选 Deeplink 的参数、页面或动作、筛选理由及代码证据。
未展开的低优先级入口保留基本信息并标记「已发现，参数未展开」。
另列通知能力与友商接入线索，区分事实、推测和待验证项。
工具失败或分析未发现不等于不支持；静态分析不等于实机跳通。

## 结构化分析字段

| 字段 | 允许值 |
|------|--------|
| `source_type` | `static_manifest` \| `static_code` \| `verified` |
| `confidence` | `confirmed` \| `inferred`（不要写 high/medium/low） |
| `analysis_depth` | `discovered`（仅发现）\| `expanded`（已展开参数） |
| `intent_conditions` | **对象数组**，不要写成 action/category 字符串数组。形如 `[{"actions":[...],"categories":[...],"data":[...]}]` |
| `params` | `[{"name","required"?,"meaning"?,"evidence"?}, ...]` |
| `inferred_destination` | **每条必填**：AI 粗略推测的跳转界面（见下） |
| `target_action` | 代码/证据确认的目标动作；未确认可留空 |

代码层证据可将 `source_type` 提为 `static_code`；实机验证用 `verified`。

### 跳转界面推测（inferred_destination，必填）

每条 Deeplink **都要**给出「跳转到什么界面」的中文业务推测。动脑子翻译路径含义，
不要复述英文 slug。

- 依据 `scheme` / `host` / `path` 片段，结合该 App 是做什么的来推断用户会落到哪类功能页。
  好的例子：
  - `/miniapp-food` → 「外卖点餐小程序页（推测）」
  - `/qr` → 「扫码收付款页（推测）」
  - `/ep-gift-money` → 「礼金转账页（推测）」
  - `/goto/pinreset` → 「PIN 码重置页（推测）」
  - `/telenor-bundles` → 「Telenor 话费套餐页（推测）」
  - `/bill-payment` → 「账单缴费页（推测）」
- **禁止**写成「miniapp food 相关页面」「ep gift money 相关页面」这类把路径拆开复述的空话。
- 只是推测时，用中文自然语言并带「（推测）」；不要写成已确认。确有代码证据指向
  具体页面时，可在 `target_action` 写确认动作，`inferred_destination` 仍保留可读中文界面名。
- 信息极少无法判断时，写「应用内功能页（推测，路径含义不明确）」，不要留空，也不要输出英文 slug。

### 结果结构示例

```json
{
  "package_name": "com.example.app",
  "app_label": "Example",
  "entries": [
    {
      "scheme": "https",
      "host": "example.com",
      "path_pattern": "/pay",
      "component": "com.example.app.PayActivity",
      "exported": true,
      "enabled": true,
      "permission": null,
      "intent_conditions": [
        {
          "actions": ["android.intent.action.VIEW"],
          "categories": ["android.intent.category.DEFAULT", "android.intent.category.BROWSABLE"],
          "data": [{"scheme": "https", "host": "example.com", "path": "/pay"}]
        }
      ],
      "params": [
        {"name": "amount", "required": true, "meaning": "支付金额", "evidence": "PayActivity.onCreate 读取 getQueryParameter"}
      ],
      "target_action": "打开支付页",
      "inferred_destination": "支付/收银台页（推测）",
      "note": null,
      "source_type": "static_code",
      "confidence": "confirmed",
      "analysis_depth": "expanded"
    }
  ]
}
```
