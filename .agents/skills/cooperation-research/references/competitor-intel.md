# 友商情报分析字段

一条记录 = 「某 App 与某友商/OEM 在某能力上的合作」。

## 字段枚举

| 字段 | 允许值 |
|------|--------|
| `vendor` | 友商 / OEM 名称，如「小米」「华为」「OPPO」 |
| `capability` | 合作能力，如「Widget」「灵动岛」「高优先级通知」 |
| `status` | `rumored` / `in_progress` / `integrated` / `launched` / `deprecated`（中文如「已接入」会被归一） |
| `source_type` | `public_info` \| `static_code` \| `verified` |
| `confidence` | `confirmed` \| `inferred`（不要写 high/medium/low） |
| `description` | 合作内容的自然语言描述 |
| `source_url` | 证据链接（报道、文档、商店页）；没有可省略 |
| `note` | 补充说明、适用地区 / 版本 |

`vendor` 与 `capability` 不能同时为空。代码层证据可将 `source_type` 提为 `static_code`；
实机或官方确认用 `verified`。

## 结果结构示例

```json
{
  "package_name": "com.xingin.xhs",
  "app_label": "小红书",
  "entries": [
    {
      "vendor": "小米",
      "capability": "Widget",
      "description": "小红书在小米设备上接入桌面小组件，支持笔记 / 热搜卡片。",
      "status": "launched",
      "source_type": "public_info",
      "confidence": "confirmed",
      "source_url": "https://example.com/xiaohongshu-mi-widget",
      "note": "公开报道；适用机型与系统版本待核对。"
    }
  ]
}
```
