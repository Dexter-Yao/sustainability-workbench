# 晉澧精密 · 港交所合成案例

以虛構企業和繁體中文原件試用港交所報告。繁體與英文報告共享同一批資料，各自使用對應的輸入配方。

## 在工作台試用

1. 按[安裝說明](../../../../../SETUP.zh-CN.md)選擇獨立資料目錄並設定模型。
2. 建報時選港交所繁體或英文。依[繁體報告配方](./jinli_report_inputs.zh-Hant.yaml)或[英文報告配方](./jinli_report_inputs.en.yaml)填寫公司、報告期及適用的評分和指標。
3. 上傳 [Word 原件](./materials_docx/)，依[資料清單](./jinli_materials.yaml)填寫文件說明。生成後閱讀正文、核對來源和匯出 Word。

在 Codex 試用繁體報告，請使用[報告面板指南](../../../../../plugins/codex/report-editor/README.md)。

## 維護與驗收

- [材料源文](./materials/)保留合成事實。改動後用[資料轉換腳本](./build_materials.py)從 Markdown 重建 Word 原件。
- [配方生成器](./build_run_fixtures.py)重算報告輸入和資料清單的指紋。修改派生檔後核對它們與資料源一致。
- 無頭回歸見[專案驗證說明](../../../../../AGENTS.md#验证)。同一批原件會分別驗證繁體與英文知識包的輸入和 Word 渲染。
