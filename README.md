# Sustainability Workbench

**Draft, review, and export source-traceable ESG and sustainability reports on your own computer.**

[简体中文](./README.zh-CN.md) · [Install and run](./SETUP.md) · [Try the sample data](#try-the-sample-data) · [Handbook in Chinese](./docs/handbook/README.md)

## Can AI help prepare an ESG report?

ESG teams can collect policies, records, and metrics in one workspace, see which disclosures need input, and trace draft passages back to available evidence before sharing a report for review.

![Report body and sources from the fictional Jinli company’s HKEX report](./docs/images/report-provenance.zh.png)

## Prepare a report

1. **Set the scope.** Choose a disclosure standard and report language. Enter the company and reporting period, then complete the applicable materiality assessment and metrics.
2. **Gather facts.** Submit existing documents for processing or use the guided topic questions. The preparation checks show which inputs still need attention.
3. **Draft and review.** The workbench drafts sections from the material and answers provided. Select a paragraph to inspect its available sources. Double-click an editable paragraph to revise it in place.
4. **Check and export.** Resolve anything that blocks export, then download an editable Word document. The generation page also provides an annotated review version when available. The responsible professionals assess the disclosure and provide any required assurance.

## Supported standards and languages

| Report setup | Disclosure standard |
| --- | --- |
| HKEX · English or Traditional Chinese | Hong Kong Stock Exchange ESG Reporting Code, Appendix C2, including the Part D climate-related disclosures. [HKEX rules and guidance](https://www.hkex.com.hk/Listing/Sustainability/ESG-Academy/Rules-and-Regulations?sc_lang=en) |
| Mainland A-share exchanges · Simplified Chinese | The Shanghai Stock Exchange knowledge package lets you name the Shanghai, Shenzhen or Beijing exchange’s sustainability reporting guidelines as the reporting basis. [SSE Guideline No. 14](https://www.sse.com.cn/lawandrules/sselawsrules2025/stocks/mainipo/c/c_20250516_10779150.shtml) |

## Run the standalone workbench

Follow the [setup guide](./SETUP.md) to install and start the workbench, configure a model, and locate your local files. Remote model requests send the input needed for each task to the endpoint you configure. See [data handling](./SECURITY.md#handling-of-credentials-and-company-data).

## Try the sample data

Use [Jinli](./backend/tests/fixtures/local_e2e/jinli/README.md) to try an HKEX report, or [Shengyuan](./backend/tests/fixtures/local_e2e/shengyuan/README.md) to try the A-share workflow. Both examples include fictional company data and Word files you can upload.

[Architecture and knowledge packages](./docs/architecture.md) · [Codex report panel (Chinese)](./plugins/codex/report-editor/README.md) · [Contributing](./CONTRIBUTING.md) · [MIT license](./LICENSE)
