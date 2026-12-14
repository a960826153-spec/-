# 第 14 組 AWS 部署與驗收報告

2026 年 12 月 8 日以 AWS Academy `us-east-1` 執行。以下為合成文件測試，有實際 Textract 回應、S3 條件式寫入結果及 CloudWatch 執行記錄。

## LAYOUT 與 DetectDocumentText 比較

兩模式使用相同的 20 份合成 PDF、標準答案、修正版欄位解析器和 85 分信心門檻。Detect 欄位結果由前次保存的 AWS 回應重算，API 延遲保留前次量測。LAYOUT 逐檔執行 AWS API。

| 項目 | DetectDocumentText | AnalyzeDocument LAYOUT |
| --- | ---: | ---: |
| API 成功 | 20／20 | 20／20 |
| 整體欄位正確率 | 114／117（97.44%） | 114／117（97.44%） |
| 繁中來源欄位 | 56／58 | 56／58 |
| 英文來源欄位 | 58／59 | 58／59 |
| 原件有值但漏取 | 0／117 | 0／117 |
| 待審／需覆核／補件 | 8／9／3 | 8／9／3 |
| API 平均延遲 | 853.01 ms | 1,344.98 ms |
| API 延遲中位數 | 782.87 ms | 1,320.61 ms |

LAYOUT 多回傳 141 個版面區塊，包含標題、內文、頁尾及鍵值區塊。兩種模式的欄位流程目前都採用 LINE 文字與幾何座標。這批文件有相同的三個錯誤，兩筆姓名繁簡字形差異，以及一筆金額把英文字母 O 轉成數字 0。日常自動化採用 DetectDocumentText，LAYOUT 保留供需要版面區塊的後續比較。

## 端到端驗收

| 階段 | 驗收結果 |
| --- | --- |
| S3 來源 | `fincloud-loan-team14-2026` 的 `raw/team14-automation/` 專用前綴。只觸發此路徑下的新 `.pdf` 物件。 |
| Lambda | `team14-ocr-automation` 已啟用，Python 3.12、256 MB。兩份虛構試件均由 S3 事件自動處理。 |
| OCR 分流 | `team14-01` 六欄一致，姓名低信心進人工覆核。`team14-11` 原件缺少每月收入，進補件分流。 |
| CloudShell 覆核 | 實際完成「欄位已核對」及「需補件」各一筆，兩案均顯示已覆核。 |
| 稽核讀回 | 私有 S3 稽核紀錄兩筆都讀回，AES256 加密，均核對處理結果 ETag 相符。匯出副本遮蔽覆核身分與帳號識別資訊。 |
| 日誌 | CloudWatch 保留 14 天。兩次 Lambda 分別計費 4,161 和 4,033 ms，平均約 4.10 秒。 |

事件規則初次寫入後已生效。驗證腳本原先把 AWS 回傳的 `Prefix`／`Suffix` 當成與請求不同的欄位，造成讀回檢查誤報。已補上大小寫與順序的正規化測試，並以實際上傳與事件結果驗證已讀回的規則。原始 PDF、現有 DynamoDB 案件與原有 IAM 角色均保留。

覆核介面位於 AWS CloudShell。實際執行套件已解壓至 `~/team14-automation.5cbqpYSH/digital-loan`。登入相同 AWS Academy 帳號後，可用 `python3 -B automation/review.py list` 查看兩筆紀錄。架構圖、20 份 LAYOUT 回應與逐欄圖表位於專案 `digital-loan/architecture/` 和 `digital-loan/ocr-evaluation/results/layout-live/`，端到端證據在 `digital-loan/automation/evidence/`。

## 成本與維運

這次測試的 Textract 牌價為 20 頁 LAYOUT 加兩頁 Detect，約 US$0.083，另有少量 AWS 請求與日誌費用。按每月 1,000 頁與兩次 Lambda 實測的平均計費時間估算，日常 Detect 自動化約 US$1.57／月。若同一批文件也全部跑一次 LAYOUT，約 US$5.57／月。

S3 觸發已保留啟用，後續上傳測試 PDF 會再次執行 OCR。已驗收的是課程用私有覆核與稽核流程。正式環境的專用最小權限角色、CloudTrail 資料事件與不可竄改保存另需權限和成本核准。
