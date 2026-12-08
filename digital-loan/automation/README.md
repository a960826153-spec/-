# AWS 自動化、人工覆核與稽核

## 路徑與責任

| 層 | 資源 | 用途 |
| --- | --- | --- |
| Raw | S3 `raw/team14-automation/` | 隔離的虛構 PDF 輸入 |
| Processed | S3 `processed/team14-automation/` | 事件識別、OCR、來源行、信心、分流 |
| Review | S3 `audit/team14-automation/` | 以當前 AWS 角色記錄覆核結果、原因、時間及來源結果 ETag |
| Operations | CloudWatch `/aws/lambda/team14-ocr-automation` | Lambda 請求、錯誤碼與狀態，保留 14 天 |

源物件的鍵與版本或 ETag 用於產生穩定案件 ID。只處理 `team14-*.pdf` 虛構測試檔，結果與稽核分別寫入不同前綴。S3 先做條件式占位，重複事件不再叫 OCR；完成時用占位 ETag 條件式更新。函式中斷時可保留 `PROCESSING`，企劃演示以 CloudWatch 查明後、用新的測試檔名重新提交。S3 的事件傳送可能重複，因此不要直接重送相同物件來試圖恢復。

## CloudShell 操作

在專案 `digital-loan/` 執行。用帳號已存在的 `LabRole`，函式呼叫權限限定同帳號的專題 bucket。部署前讀取既有事件設定、保留其他規則，新增精確前綴與 `.pdf` 後綴。

```bash
python3 -B -m unittest discover -s tests -v
ROLE=$(aws iam get-role --role-name LabRole --query Role.Arn --output text)
python3 -B automation/deploy.py --role-arn "$ROLE" --approved
python3 -B automation/smoke.py --approved
```

覆核人員在同一 AWS Console 的 S3 檢查 Raw PDF，再從 CloudShell 列出、檢視並登記虛構案件。介面可記錄「欄位已核對」「需補件」或「升級人工調查」。覆核紀錄採條件式寫入，每案一筆，並標明 STS 呼叫者及來源結果 ETag。

```bash
python3 -B automation/review.py list
python3 -B automation/review.py show CASE_ID
python3 -B automation/review.py review CASE_ID
```

如需停止新事件，在 AWS S3 的 Event notifications 移除專用規則 `team14-ocr-automation-pdf`。保留其他規則、原始文件及既有紀錄。針對先前輸出，原始 S3 和現有 `LoanApplications` 沿用既有做法。

## 治理邊界

AWS Academy 使用共用 `LabRole`。目前提供課程演示所需的狀態追蹤、重複防護、覆核者資訊、S3 加密與 CloudWatch 留存。正式上線仍須專用最小權限角色、獨立覆核權限、AWS CloudTrail 資料事件與不可竄改的稽核保存策略。這些功能需要獨立帳號權限及成本審核。本流程僅收合成資料。

[成本重算](../cost/AUTOMATION_COST.md) · [AWS S3 與 Lambda 事件文件](https://docs.aws.amazon.com/lambda/latest/dg/with-s3.html)
