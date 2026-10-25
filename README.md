# 東京行き 運賃アラート（完全無料版）

Googleフライトの価格を1日1回チェックし、エコノミー・プレミアムエコノミー・ビジネスのどれかで安い運賃が出たら、Telegramに通知します。費用はかかりません。

| 役割 | 使うもの | 費用 |
|---|---|---|
| 運賃データ | fast-flights（Googleフライトの結果を取得） | 無料 |
| セール情報 | Secret Flying / The Flight Deal のRSS | 無料 |
| 実行 | GitHub Actions（毎日 東部時間 朝7時台、1回25〜30分） | 無料（月850分前後。Organizationの無料枠は月2,000分） |
| 通知 | Telegram | 無料 |

## 何を見張るか

出発日は 2026/11/18 を起点に4週間おき、1年先まで（約13日程）。滞在は21日。

| 監視枠 | 区間 | 目標額（往復） |
|---|---|---|
| ✈️ CLT発 エコノミー | シャーロット→羽田・成田（全社） | $900 |
| 💺 CLT発 プレミアムエコノミー | シャーロット→羽田・成田（全社） | $1,800 |
| 💼 CLT発 ビジネス | シャーロット→羽田・成田（全社） | $4,000 |
| 🟢 ZIPAIR Full-Flat | ロサンゼルス・サンフランシスコ・ヒューストン→成田（ZIPAIR直行便。片道ずつ検索して合計） | $1,500 |

ZIPAIRの表示額は座席だけの運賃です（機内食・受託手荷物・Full-Flatの座席指定は別料金）。シャーロットから出発空港までの便は別に手配が必要です。

**通知する条件**（どれか1つ）
- 往復が目標額以下
- その日程のふだんの相場（過去の中央値）より15%以上安い ＝ 急落
- その枠の全日程を通じた最安記録を3%以上更新
- RSSに「日本・東京」と「米国発」を含むセール記事が出た（RSSは**2時間おき**にチェック）

同じ日程は、さらに3%下がるか、いったん相場に戻ってから再び下がるまで再通知しません。
毎週月曜に枠ごとの「最安の日程トップ3」が届きます（ボットが動いている確認にもなります）。
3日続けて価格が取れないと警告が届きます。

## 設定手順（iPhoneのSafariでできます）

**1. Organizationの中にリポジトリを作る**
Organizationのページ →「Repositories」→「New repository」。
Ownerが**Organization名**になっていることを確認し、名前（例：`fare-alert-bot`）を付けて Private で作成。

**2. ファイルを入れる**
「Add file → Upload files」で `bot.py` `config.py` `requirements.txt` `README.md` の4つをアップロードして「Commit changes」。

**3. ワークフローを作る**
「Add file → Create new file」で、ファイル名の欄に
`.github/workflows/fare-alert.yml`
と入力（`/` を打つと自動でフォルダになります）。`fare-alert.yml` の中身を全部貼り付けて「Commit changes」。

**4. Telegramの情報を登録**
リポジトリの Settings → Secrets and variables → Actions → New repository secret で2つ登録。
- `TELEGRAM_BOT_TOKEN`
- `TELEGRAM_CHAT_ID`

**5. 書き込み権限をオン（2か所）**
- Organizationの Settings → Actions → General → Workflow permissions →「Read and write permissions」→ Save
- リポジトリの Settings → Actions → General → Workflow permissions →「Read and write permissions」→ Save

**6. テスト**
Actions → fare-alert → Run workflow → mode に `test` と入れて実行。
Telegramに「✅ テスト通知」が届き、ログ（Run bot の行）に `$` 付きの価格が出ていれば成功です。

**7. 本番スタート**
もう一度 Run workflow（mode は `normal` のまま）。以後は毎日自動で動きます。

## 調整したいとき（`config.py`）

| 項目 | 意味 | 初期値 |
|---|---|---|
| `WATCHES` の `threshold` | 枠ごとの目標額（往復USD） | 上の表のとおり |
| `WATCHES` | 枠の一覧。1つコピーすれば別の路線・クラスも追加できる。不要な枠は丸ごと消せばよい | 4枠 |
| `ANCHOR_DATE` | 出発日の起点。Googleで日付指定した出発日の**2週間後**にすると、合わせて2週間おきのカバーになる | `2026-11-18` |
| `STEP_DAYS` | 出発日の間隔 | `28` |
| `STAY_DAYS` | 滞在日数。`[14, 21]` にすると検索回数は2倍 | `[21]` |
| `DROP_PCT` | 急落とみなす割合（%） | `15` |

## 知っておくこと

- **最初の5日間**は価格履歴をためる期間なので、「急落」の通知は出ません（目標額以下の通知は初日から出ます）。
- fast-flightsは非公式の仕組みなので、Googleの画面変更で止まることがあります。警告が届いたら、ライブラリの更新を待つか、`search_fare()` だけをIgnavなど有料APIに差し替えます。
- 検索は1日150回程度、間隔を6〜15秒空けた控えめな使い方です。
- 価格履歴は `state.json` に保存され、毎日自動でコミットされます。

## 手動実行のモード

| mode | 内容 |
|---|---|
| `normal` | 通常（検索→判定→通知→保存） |
| `test` | テスト通知を送り、1日程だけ検索（保存しない） |
| `dry-run` | 通知せずログに結果を出すだけ（保存しない） |
| `rss` | セール情報のRSSだけをチェック（数十秒で終わる） |
