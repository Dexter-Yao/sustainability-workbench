# Word 图表中文字体

Word 导出的重要性矩阵和指标图出现中文方框时，可以把支持中文的 `.ttf` 或 `.otf` 放到本目录，例如思源黑体。渲染器会先注册这里的字体，再从可用字体中按候选顺序选用。候选名称与位置见[图表字体配置](../../src/sustainability_desk/export/chart_fonts.py)。
