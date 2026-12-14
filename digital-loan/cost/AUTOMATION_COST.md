# 第 14 組｜OCR 自動化成本試算

## 期末簡報採用的估價

北維吉尼亞 `us-east-1`，2026 年 12 月 12 日估價。每月 1,000 份單頁 PDF，預付 US$0、月費 US$1.56、12 個月 US$18.72。

| 服務 | 每月用量假設 | 月費（美元） |
| --- | --- | ---: |
| Textract DetectDocumentText | 1,000 頁 | 1.50 |
| S3 Standard | 0.6 GB、PUT 與 GET 各 3,000 次 | 0.03 |
| Lambda x86 | 1,000 次、256 MB、平均計費 4.097 秒 | 0.02 |
| CloudWatch Logs | 匯入 0.02 GB、存檔約 0.003 GB | 0.01 |

未扣免費額度。DynamoDB、補件重跑與跨區傳輸另計。 [AWS Pricing Calculator 分享估價](https://calculator.aws/#/estimate?id=57ffd5598e770e6a7a0b340c8da6a635ab3f1f62)

## 先前用量情境

區域為美東維吉尼亞北部 `us-east-1`。沿用期中每月 1,000 份單頁 PDF 的工作量。以下為按量牌價估算，實際帳單會受免費額度、資料傳輸及使用量影響。

| 項目 | 假設 | 月費（美元） |
| --- | --- | ---: |
| Textract DetectDocumentText | 1,000 頁 × 0.0015 | 1.5000 |
| Lambda 請求 | 1,000 × 0.20／百萬次 | 0.0002 |
| Lambda 運算 | 1,000 × 0.25 GB × 4.097 秒 × 0.0000166667／GB 秒 | 0.0171 |
| S3 Standard 儲存 | 原始檔、結果、覆核共 1 GB 月 × 0.023 | 0.0230 |
| S3 PUT | 4,000 次 × 0.005／千次，含上傳、占位、完成與覆核 | 0.0200 |
| S3 GET／HEAD | 5,000 次 × 0.0004／千次 | 0.0020 |
| S3 LIST | 100 次 × 0.005／千次 | 0.0005 |
| CloudWatch Logs | 每月 0.01 GB 寫入 × 0.50，另估 14 天儲存 | 0.0051 |
| **合計** | **日常 DetectDocumentText 流程** | **約 1.57** |

若額外對 1,000 頁全部執行一次 `LAYOUT`，按 0.004 美元／頁加計 4.00 美元，每月約 5.57 美元。比較實驗的 20 頁 `LAYOUT` 約 0.08 美元，兩份自動化試件約增加 0.003 美元 Textract 費用，另有少量 S3、Lambda 與日誌費用。

這是隔離演示流程的邊際成本。期中 DynamoDB 資料表的既有費用、跨區傳輸、額外重試、S3 物件逐月累積與啟用完整 CloudTrail 資料事件均需另計。Lambda 採兩次 CloudWatch `Billed Duration` 的平均值（4,161 ms 和 4,033 ms），以 256 MB 計費。舊版 `FORMS` US$50／月留作期中基準。

Textract 價格已透過 AWS Price List 核對，使用 2026 年 11 月 18 日發布的美東維吉尼亞北部價目。對應項目為 `USE1-SyncTextPagesProcessed`、`USE1-SyncLayoutPagesProcessed` 的首個用量級距。 [AWS us-east-1 Textract 牌價資料](https://pricing.us-east-1.amazonaws.com/offers/v1.0/aws/AmazonTextract/current/us-east-1/index.json) · [Lambda 定價](https://aws.amazon.com/lambda/pricing/) · [S3 定價](https://aws.amazon.com/s3/pricing/) · [CloudWatch Logs 定價](https://aws.amazon.com/cloudwatch/pricing/)
