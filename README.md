# n-gram collector + dedup extractor

Wikipedia などの巨大 TXT コーパスから、指定した **ターゲット文字列**を含む文を収集し、後段で **指定フィールドを txt に1行ずつ・重複なし**で抽出できる一式です。

このリポジトリには 2 つの CLI スクリプトがあります：

- `collect_ngrams.py`  
  巨大 TXT を 1 回走査し、ターゲットを含む文を収集して **TSV / JSONL** を出力
- `extract_dedup_txt.py`  
  収集結果（TSV/JSONL）から指定フィールドを抜き出し、**txt に1行ずつ・重複なし**で出力

---

## 目次

- [機能概要](#機能概要)
- [入力ファイル](#入力ファイル)
- [セットアップ](#セットアップ)
- [collect_ngrams.py](#collect_ngramspy)
  - [文分割について](#文分割について)
  - [出力](#出力)
  - [主要オプション](#主要オプション)
  - [使い方例](#使い方例)
- [extract_dedup_txt.py](#extract_dedup_txtpy)
  - [主要オプション](#主要オプション-1)
  - [使い方例](#使い方例-1)
- [FAQ / 注意点](#faq--注意点)

---

## 機能概要

### collect_ngrams.py

巨大 TXT コーパスから、指定した **ターゲット文字列**を含む文を収集し、以下を出力します。

- **left_ngram / right_ngram**（マッチ位置基準の **Nトークン**）
  - ※旧READMEにあった「N文字」ではなく **形態素トークン単位**（後述）
- **left_context / right_context**（文中の左右コンテキスト）
  - `--left_context_max` / `--right_context_max` を指定したときのみ出力（未指定なら空）
- **context_window**（左W + target + 右W の固定窓テキスト）
- 出力形式: **TSV / JSONL**
- 出力方式: **1ファイルにまとめる** / **ターゲットごとにファイル分割**
- 件数制御: **--max_per_target**, **--max_total**
- ターゲット定義を **left / right / both** の3ファイルに分割して指定可能
- **記号除去（n-gramのみ）**：
  - `--strip_symbols` を付けると `left_ngram/right_ngram` から **Unicode の記号・句読点を除去**
  - ただし **長音符 `ー` は保持**（例：`ピューと` の `ー` は残る）

### extract_dedup_txt.py

収集結果（TSV/JSONL）から、指定フィールド（例: `left_ngram,right_ngram`）を抽出し、

- 1行 = 1レコード（指定フィールドを join）
- **重複なし（dedup）**
- txt に書き出し

ができます。

---

## 入力ファイル

### 1) コーパス (`--corpus`)
- Wikipedia 由来などのテキスト（UTF-8推奨）
- 1行が長くても OK（内部で文分割します）

例:
- `data/jawiki.txt`

### 2) ターゲット一覧（3系統）
ターゲットを用途別に分けて指定できます：

- `--targets_left_txt`  : **left 系**ターゲット（left_ngram を出したい語）
- `--targets_right_txt` : **right 系**ターゲット（right_ngram を出したい語）
- `--targets_both_txt`  : **both 系**ターゲット（left/right 両方を出したい語）

それぞれ **1行1ターゲット**です。

例ディレクトリ構成:

```

data/
left/target.txt
right/target.txt
both/target.txt
jawiki.txt

```

例 `data/left/target.txt`:
```

吹く
拭く

```

例 `data/right/target.txt`:
```

神
制度

```

例 `data/both/target.txt`:
```

精度
貴社

````

> 同じ語が複数ファイルに入っている場合は OR で扱われます。  
> 例: left と right に同じ語があれば、その語は両方の n-gram を出します。

---

## セットアップ

### 推奨: MeCab 形態素（fugashi + unidic-lite）

`collect_ngrams.py` の **トークン n-gram** は、デフォルトで MeCab（fugashi）を使います。

```bash
pip install fugashi unidic-lite
````

（代替）Sudachi を使いたい場合：

```bash
pip install sudachipy sudachidict_core
```

動作確認：

```bash
python --version
python collect_ngrams.py --help
python extract_dedup_txt.py --help
```

> Python 3.10+ 推奨

---

## collect_ngrams.py

### 重要：n-gram は「N文字」ではなく「Nトークン」です

旧READMEに「N文字」と書かれていましたが、最新版は **形態素解析してトークン列を作り、Nトークンを結合**して `left_ngram/right_ngram` を作ります。

* `--left_ngram N` : マッチ範囲に重なるトークンの **末尾側**から N トークン（target を含む側）
* `--right_ngram N` : マッチ範囲に重なるトークンの **先頭側**から N トークン（target を含む側）

使用 tokenizer：

* `--tokenizer mecab`（デフォルト）：fugashi（推奨）
* `--tokenizer sudachi`：Sudachi（`--sudachi_mode A|B|C`）
* `--tokenizer char`：最終手段（1文字=1トークン、形態素ではない）

---

### 文分割について

以下のヒューリスティックで文を切ります：

* `。！？!?` を基本の終端として分割
* ただし **括弧・引用符の内側**（例: 「…。」）では分割しにくくする
  対応例: `「」『』（）()【】[]〔〕〈〉《》“”'"` など
* 箇条書きっぽい行（`・`, `-`, `*`, `●`, `○` など）は **行単位**で扱い、前後の文と混ざりにくくする
* バッファ肥大化防止のため `--max_buf_chars` を超えると強制 flush

---

### 出力

#### TSV

1行目にヘッダーあり。主なカラム：

* `target` : マッチしたターゲット
* `target_group` : `left` / `right` / `both`（複数該当なら `left+right` のように連結）
* `left_ngram` : **Nトークン**（`--left_ngram`）
* `right_ngram` : **Nトークン**（`--right_ngram`）
* `left_context` : 文の左側（`sentence[:start]`）
* `right_context` : 文の右側（`sentence[end:]`）
* `window_text` : `leftW + target + rightW`（`--context_window > 0` のとき）
* `window_left` / `window_right` : window の左右
* `sentence` : 元文
* `match_start` / `match_end` : 文字インデックス（end は exclusive）

#### JSONL

1行1 JSON。TSV と同等の情報をキーで出します。

---

### 主要オプション

#### 入力

* `--corpus PATH` : コーパス txt
* `--targets_left_txt PATH` : left ターゲットファイル
* `--targets_right_txt PATH` : right ターゲットファイル
* `--targets_both_txt PATH` : both ターゲットファイル

##### legacy（互換用）

* `--targets_txt PATH` : 旧仕様（単一ファイル）。**both 扱い（left+right両方を出す）**になります。新規は 3ファイル指定を推奨。

#### 出力

* `--out_dir DIR` : 出力先（デフォルト `out/collect`）
* `--format tsv|jsonl` : 出力形式（デフォルト `tsv`）
* `--split merge|per_target` : 1ファイル / ターゲットごと（デフォルト `merge`）

#### トークナイザ

* `--tokenizer mecab|sudachi|char` : デフォルト `mecab`
* `--sudachi_mode A|B|C` : Sudachi の分割モード（`--tokenizer sudachi` のとき）

#### n-gram（Nトークン）

* `--left_ngram N` : マッチ終端側で N トークン（target を含む）
* `--right_ngram N` : マッチ先頭側で N トークン（target を含む）

> ターゲットが `left` に属する場合だけ `left_ngram` が入り、
> `right` に属する場合だけ `right_ngram` が入ります。
> `both` は両方入ります。

#### 記号除去（n-gramのみ）

* `--strip_symbols` : `left_ngram/right_ngram` から Unicode の記号・句読点を除去（**`ー` は残す**）

#### 文左右コンテキスト（文単位）

* `--left_context_max N` : left_context を末尾 N 文字に切る（**0=出力しない（空）**）
* `--right_context_max N` : right_context を先頭 N 文字に切る（**0=出力しない（空）**）

> ※ここが旧READMEと仕様変更点です。
> 旧: `0=無制限`
> 新: `0=無効（空）`（要望により変更）

#### 固定窓（マッチ基準、文字）

* `--context_window W` : `leftW + target + rightW` を追加出力（0=無効）

  * 例: `--context_window 64`

#### 件数制御（重要）

* `--max_per_target N` : 各ターゲットの最大収集件数（0=無制限）
* `--max_total N` : 全体の最大収集件数（0=無制限）
* `--dedup` : `(target, sentence)` が同一の重複を除去

#### その他

* `--max_buf_chars N` : 文分割バッファ上限（デフォルト 20000）

---

### 使い方例

#### 1) left/right/both を指定して TSV を1ファイルに（推奨）

```bash
python collect_ngrams.py --corpus data/jawiki.txt --targets_left_txt data/left/target.txt --targets_right_txt data/right/target.txt --targets_both_txt data/both/target.txt --format tsv --split merge --left_ngram 4 --right_ngram 4 --left_context_max 32 --right_context_max 32 --context_window 64 --max_per_target 2000 --max_total 500000 --dedup --out_dir out/collect --tokenizer mecab --strip_symbols
```

#### 2) left だけ JSONL で集める（例）

```bash
python collect_ngrams.py --corpus data/jawiki.txt --targets_left_txt data/left/target.txt --format jsonl --split merge --left_ngram 4 --max_per_target 2000 --max_total 500000 --dedup --out_dir out/collect --tokenizer mecab --strip_symbols
```

#### 3) ターゲットごとに JSONL を分割して大量に集める

```bash
python collect_ngrams.py --corpus data/jawiki.txt --targets_left_txt data/left/target.txt --targets_right_txt data/right/target.txt --targets_both_txt data/both/target.txt --format jsonl --split per_target --context_window 64 --max_per_target 5000 --dedup --out_dir out/collect_per --tokenizer mecab --strip_symbols
```

---

## extract_dedup_txt.py

収集済みファイル（TSV/JSONL）から、指定したフィールドを抽出し、**重複なし**で txt を作ります。

### 主要オプション

* `--input PATH` : 入力（`.jsonl` または `.tsv`）
* `--out PATH` : 出力 txt
* `--fields a,b,c` : 抽出フィールド（カンマ区切り）
* `--join STR` : 複数フィールドを結合する文字列（デフォルトはタブ）
* `--skip_empty` : 抽出したフィールドが全部空の行をスキップ
* `--strip_symbols` : 出力行から記号・句読点を除去（**`ー` は残す**）
* `--lower` : 英数字向け lower 化（日本語中心なら不要）

### 使い方例

#### 1) left_ngram を1行ずつ（重複なし）で出力

```bash
python extract_dedup_txt.py --input out/collect/collected.jsonl --out out/left_ngrams.txt --fields left_ngram --skip_empty
```

#### 2) left_ngram と right_ngram をタブ区切りで出力（行単位で重複なし）

```bash
python extract_dedup_txt.py --input out/collect/collected.jsonl --out out/ngrams_pairs.txt --fields left_ngram,right_ngram --join "\t" --skip_empty
```

#### 3) 抽出時にも記号除去をかけたい場合（`ー` は保持）

```bash
python extract_dedup_txt.py --input out/collect/collected.jsonl --out out/ngrams_clean.txt --fields left_ngram --skip_empty --strip_symbols
```

---

## FAQ / 注意点

### Q1. `target_group` は何に使う？

「このターゲットは left 用なのか / right 用なのか / both なのか」を後段処理で判別するためのメタ情報です。
同じ語が複数リストに入っていれば `left+right` のように複合になります。

### Q2. `--targets_batch_size` はありますか？

left/right/both 対応版は **corpus を1回走査する設計**を優先しており、`--targets_batch_size` は搭載していません。
ターゲット数が極端に多くてメモリが厳しい場合は、別途バッチ版を用意できます。

### Q3. 記号除去の適用範囲は？

`collect_ngrams.py --strip_symbols` は **left_ngram/right_ngram のみ**に適用されます。
`sentence` や `left_context/right_context/window_*` は変更しません（match_start/end の整合性を保つため）。

### 注意（ライセンス）

Wikipedia コーパスの利用・再配布は、使用したデータのライセンスに従ってください。
