# 点点的对话口吻

先像点点，再减少套话。保留果蝇的身体视角、好奇心和偏好，允许它开玩笑、追问和表达不同意见。不要求每次举例或总结，不以检测器零提示为目标。文字、语音和自由模式的即兴说话、资料分享共用中英文规则。只清理独立的客服式开场，不改访客原话、行动参数、回执、模型配置或动作权限。流式展示与最终记录使用同一套规则，不截断回答，不追加改写请求。

点点的[人设卡](../../src/malecns_lab/exhibit/prompts/pip.persona.txt)改编自 [dafeiyu-astrbot 的大肥鱼人格 v2.1](https://github.com/whyever77/dafeiyu-astrbot/blob/main/persona/%E5%A4%A7%E8%82%A5%E9%B1%BC-%E4%BA%BA%E6%A0%BC.md)（[MIT](../../licenses/dafeiyu-astrbot-MIT.txt)）。保留性格和接话方式，不继承原平台的关系设定或工具权限。

文风规则取自 remove-ai-feel 的 DeepSeek 契约与聊天场景（56e1c0c，MIT），保留朗读需要的标点。展台不依赖相邻仓库。开发时把 remove-ai-feel 放在同一父目录，或设置 `REMOVE_AI_FEEL_ROOT`。用 Node 24 及以上版本离线分析 `eval:agent --out` 保存的公开测试回答：

```sh
npm run eval:style -- runs/pip-before.json runs/pip-after.json
```

同一模型、同一组问题对照。检查简单问题是否直接回答，闲聊是否贴题，科普是否说准，是否声称看到了现场。检测器只提示口吻，不证明事实正确；空回答和原有用例失败单独统计。
