# 第 14 組 Sprint 3｜繁中 OCR 與欄位驗證

## 期中回饋與目前進度

原始 `app.py` 的 `FORMS` 流程已由團隊手動走通 S3、Textract、Python、DynamoDB 與案件讀回。歷史紀錄為 22 行、`LOAN001` 與 `DynamoDB verification: PASS`，請隨原版證據保留。Sprint 3 依老師回饋補上逐欄對照，並以 20 份有標準答案的虛構 PDF 取代隨機申貸資料 EDA。

2026 年 12 月 8 日在 AWS Academy CloudShell 的 `us-east-1` 執行 `DetectDocumentText`。已確認 `raw/loan_application_1page.pdf`（75,633 bytes，`application/pdf`）與 `LoanApplications`（`ACTIVE`，主鍵 `application_id`）。本次以新 S3 前綴測試，Sprint 3 程式僅輸出 OCR 與分流結果。

| 項目 | 目前證據 |
| --- | --- |
| 原始 MVP | 團隊提供的 `FORMS` 歷史結果 |
| 新版解析與分流 | 16 個離線測試通過，包含 20 份文件的標準答案驗證 |
| 繁中與 20 份 OCR 結果 | 20／20 成功處理，首輪欄位正確率 91.45% |
| 修正後欄位解析 | 重用同一批 AWS 回應離線重算，欄位正確率 97.44% |
| LAYOUT | AWS 比較已完成，20／20 成功，114／117（97.44%） |
| 自動化 | Lambda、S3 事件、CloudShell 覆核及 S3 稽核已驗收，詳見 [AWS 部署報告](AWS_DEPLOYMENT_REPORT.md) |

## 實際測試結果

原始英文 PDF 回傳 22 行。與 S3 原檔逐欄核對，六欄皆正確。申請編號 `LOAN001`、姓名 `Test User A`、月收入 50,000、月支出 20,000、申貸金額 300,000、期限 36 個月。PDF 印刷的期限未標單位，程式以月解讀。繁中試件 `team14-01.pdf` 六欄也都與標準答案一致，姓名信心 81.05 低於 85，因此分流 `NEEDS_REVIEW`。

| 指標 | AWS 首輪 | 同一份 AWS 回應，修正解析器後離線重算 |
| --- | ---: | ---: |
| API 成功 | 20／20 | 沿用 20 筆已保存回應 |
| 欄位辨識正確率 | 107／117（91.45%） | 114／117（97.44%） |
| 來源有值但 OCR 未解析 | 6／117（5.13%） | 0／117（0%） |
| 來源本身缺少必填欄 | 3／120（2.50%） | 3／120（2.50%） |
| 等待人工審核 `PENDING_REVIEW` | 7 | 8 |
| 需人工覆核 `NEEDS_REVIEW` | 8 | 9 |
| 補件分流 `NEEDS_SUPPLEMENT` | 5 | 3 |
| 成功 API 延遲 | 平均 853.01 ms，中位數 782.87 ms | 沿用原始量測 |

首輪辨識失敗及疑義事件包含低信心 10 次、漏欄 6 次、欄值不符 2 次、格式或原字串不符 2 次。依回應的座標修正同行欄名與欄值配對，並接受 OCR 輸出的 `NT $`。修正後的 114／117 使用同一批開發樣本，評估的是解析改善。仍有兩筆姓名的「虛」被寫成「虚」，一筆原件 `3O0,000` 被讀成 `300,000`。後者在一般格式檢核中會像有效金額，因此需回原件確認，尤其應避免把 `PENDING_REVIEW` 當成自動核准。

原始單頁與繁中試件見 [單頁證據](ocr-evaluation/results/single-page/)。批次包含 [首輪摘要](ocr-evaluation/results/detect-baseline/summary.json)、[逐欄核對 CSV](ocr-evaluation/results/detect-baseline/field-comparison.csv)、[欄位正確率圖](ocr-evaluation/results/detect-baseline/field-accuracy.png)、[失敗事件圖](ocr-evaluation/results/detect-baseline/failure-types.png) 與 [案件狀態圖](ocr-evaluation/results/detect-baseline/case-status.png)。修正後的 [離線重算摘要](ocr-evaluation/results/parser-replay/summary.json) 與原批次保存於各自的目錄。

## API 選擇與同步限制

| 模式 | 用途 | AWS 官方列出的語言範圍 |
| --- | --- | --- |
| `DetectDocumentText` | 優先測試，擷取 LINE 與 WORD | 包含印刷繁體中文 |
| `AnalyzeDocument LAYOUT` | 已實測的版面比較模式，欄位評估使用 LINE | 包含印刷繁體中文 |
| `AnalyzeDocument FORMS` | 原版的 key-value 表單辨識 | 英、法、德、義、葡、西 |

`DetectDocumentText` 和 `AnalyzeDocument` 在 `us-east-1` 可用。同步 PDF 使用同區域 S3 物件、單頁、無密碼且非 XFA。服務配額頁列同步上限 10 MB，API 的 `Document` 型別頁另列 S3 物件 5 MB。本計畫保守採用 5 MB。繁中測試使用印刷字型。 [語言支援](https://docs.aws.amazon.com/textract/latest/dg/supported-languages.html) · [同步處理](https://docs.aws.amazon.com/textract/latest/dg/sync.html) · [文件配額](https://docs.aws.amazon.com/textract/latest/dg/limits-document.html) · [輸入格式](https://docs.aws.amazon.com/textract/latest/APIReference/API_Document.html) · [區域與 API](https://docs.aws.amazon.com/general/latest/gr/textract.html)

## 欄位核對與分流

六欄皆列為 Sprint 3 實驗必填欄位。金額以 TWD 十進位字串統一，期限換算為月，未標期限單位時按月解讀。換行的值保留欄名與值兩行的來源序號，並取較低的信心分數。信心門檻暫定 85。程式記錄格式錯誤、衝突欄值、負金額、支出至少等於收入，以及貸款本金高於所填期數內的可支配收入。合理性檢查僅作為人工覆核提示。

- `PENDING_REVIEW` 代表六欄可解析，且通過基本檢查，交人工審核。
- `NEEDS_REVIEW` 代表無可讀文字、低信心、數字或欄位格式異常、欄值衝突或收支疑義。
- `NEEDS_SUPPLEMENT` 代表確認文件缺件，或有 OCR 文字但必要欄位未擷取。涉及補件時，人工先查原始文件，避免把 OCR 漏讀當成客戶漏填。若同時有低信心與缺欄，流程保留所有原因。
- API 錯誤保留服務錯誤碼及排查提示，案件分流須等取得可用回應。

## 離線驗證

在 `digital-loan/` 執行。離線測試以模擬 Textract 回應和合成文件的原始文字驗證程式，不需 AWS 或 boto3。

```bash
python3 -B -m unittest discover -s tests -v
```

20 份 PDF 含不同欄位順序、行距與版型、幣別格式、漏填、數字異常、低解析與模糊。標準答案在 `ocr-evaluation/ground_truth.json`，每份文件有原始印刷值、正規化預期值、應出現的欄位及 SHA-256。若要重建 PDF，可安裝 `reportlab`、`Pillow`，再執行 `python3 ocr-evaluation/generate_documents.py --font /path/to/traditional-chinese.ttf`。請使用有繁中字形的 TrueType 字型。樣本是合成驗證集，僅限這些情境的結果。

## CloudShell 執行

在 `us-east-1` 開啟已登入的 CloudShell，將 ZIP 上傳至 CloudShell 後解壓縮。在解壓目錄中的 `digital-loan/` 執行。先檢查套件是否已內建，缺少才安裝。

```bash
python3 -m pip install --user -r requirements-ocr.txt
python3 -B -m unittest discover -s tests -v
aws sts get-caller-identity --region us-east-1
aws s3api get-bucket-location --bucket fincloud-loan-team14-2026 --region us-east-1
aws s3api head-object --bucket fincloud-loan-team14-2026 \
  --key raw/loan_application_1page.pdf --region us-east-1
aws dynamodb describe-table --table-name LoanApplications --region us-east-1 \
  --query 'Table.{Status:TableStatus,Key:KeySchema}'
```

`LocationConstraint` 為空值時，代表 Bucket 在 `us-east-1`。獲准執行可能計費操作後，在相同 shell 貼上以下命令。先執行既有 PDF，與原件逐欄人工比對已知欄值。再以新前綴條件式上傳合成文件。繁中單頁試跑逐欄核對後再執行批次。

```bash
mkdir -p sprint3-results
python3 ocr_v2.py --approved --output sprint3-results/original-detect.json

export OCR_BUCKET=fincloud-loan-team14-2026
export OCR_PREFIX="raw/sprint3-synthetic/$(date -u +%Y%m%dT%H%M%SZ)-$(python3 -c 'import uuid; print(uuid.uuid4().hex[:8])')"
(
  set -euo pipefail
  for file in ocr-evaluation/documents/team14-*.pdf; do
    aws s3api put-object --region us-east-1 --bucket "$OCR_BUCKET" \
      --key "$OCR_PREFIX/${file##*/}" --body "$file" --content-type application/pdf \
      --if-none-match '*' --query ETag --output text
  done
)
```

確認 20 個上傳命令成功後再繼續。

```bash
python3 ocr_v2.py --approved --key "$OCR_PREFIX/team14-01.pdf" \
  --output sprint3-results/traditional-chinese-pilot.json
python3 ocr-evaluation/evaluate.py compare sprint3-results/traditional-chinese-pilot.json
python3 ocr-evaluation/evaluate.py run --approved --prefix "$OCR_PREFIX" \
  --output sprint3-results/detect-batch
```

若另外核准 `LAYOUT` 比較，可加入 `--mode layout` 並指定另一個輸出目錄。每一模式單獨統計。CloudShell 缺少 `matplotlib` 時，批次仍會保留回應、摘要與逐欄 CSV。安裝套件後可在 CloudShell 或本機重畫圖。

```bash
python3 ocr-evaluation/evaluate.py report --output sprint3-results/detect-batch
python3 ocr-evaluation/evaluate.py replay --source sprint3-results/detect-batch \
  --output sprint3-results/parser-replay
```

## 評估與缺漏率

- `summary.json` 保存總文件數、嘗試數、成功數、未執行數、逐欄正確率、OCR 缺漏率、來源缺欄率、失敗事件、實際案件狀態與 API 成功延遲。
- `field-comparison.csv` 對照印刷值、正規化期望、OCR 原始值、信心與判定。成功回應中，正確率為辨識正確的來源已填欄位除以來源已填欄位數。刻意印有異常字元的金額按原始字串對照，另外檢查是否分流覆核。
- OCR 必填欄缺漏率為成功回應中「來源有值、OCR 未取值」的欄數除以來源已填欄位數。來源刻意留白另外計算。API 失敗案例另計，無合格觀測時指標為 null。
- 三張圖依序呈現欄位正確率、失敗事件與狀態分布。同張文件可能貢獻多個失敗事件。單頁 `LINE` 數量和順序留作追溯。延遲以本機計時測量 SDK 呼叫，含網路時間。

## 排錯、成本與分工

- `InvalidS3ObjectException` 先檢查物件 key、同區域與 S3/KMS 讀取權限。`AccessDeniedException` 先查目前登入與現行角色權限。`BadDocumentException` 檢查 PDF 頁數、格式與加密。`ThrottlingException` 查配額及已執行的回應紀錄，再決定重試。
- 若換成另一份舊版 PDF，請依原件確認實際存在的欄位。辨識行數僅供追溯，每個欄值仍須查對原件。
- 依 `us-east-1` 各 API 的實際頁數與特徵重算成本，另計 S3 上傳、讀取、儲存與重跑。原有 `FORMS` 每月 US$50 估算應重新試算。 [Textract 價格](https://aws.amazon.com/textract/pricing/)
- 分工提案由 AWS 組員負責 CloudShell 與原始回應，資料組員獨立核對 PDF 與標準答案，程式組員處理解析與測試，文件組員彙整指標、架構與證據。至少由另一位組員複核欄位分數及補件判定。

架構圖提供 [可編輯 diagrams.net 原檔](architecture/sprint3-aws.drawio) 和 [PNG](architecture/sprint3-aws.png)。
