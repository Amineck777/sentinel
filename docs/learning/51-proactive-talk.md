# 51 エヴァから話しかける(声かけ。ADR 0124)

## 一言で
エヴァが自分から話しかける機能。**「いつ話すか」はコードの決まり(きっかけ → 黙る決まり)で決め、LLM は「何を言うか」の言葉づくり1回だけ**。
だから「うるさい / 静かすぎる」の調整は `config.yaml` と歯車だけで済み、LLM を替えても決まりは変わらない。

## 背景
- ここまでのエヴァは、マスターが話しかけたときだけ答えていた。おはよう・おかえり・予定の念押しなどは、向こうから言ってほしい
- ブラウザなどと並べて使うので、gemma4:e4b を「話すか迷う係」として常に回し続けられない(重い・熱い・他の作業が遅くなる)
- うるさい相手は嫌われる。**黙る理由を後から追える**ことも要る(なぜ今日は話しかけてこないのか)
- マスターの画面は覗きたくない。分かるのは最小限だけにする

## しくみ

### 全体の流れ
```
シェル(Rust)  30秒ごと  操作の有無・全画面・アバター窓が見えているか
   │ POST /v1/presence
   ▼
コア  ProactiveService.tick()  ← 30秒ごと(tick_seconds)。Python の計算だけ。LLM は呼ばない
   1. きっかけ探し  triggers.find()   「なぜ今話すのか」の候補(key 付き)を全部挙げる
   2. 黙る決まり    gate.decide()     候補から1つ選ぶ。通らなければ「黙る理由」を返す
   3. 言葉づくり    composer.compose() 話すと決めたときだけ LLM に1回。15秒で諦める
   4. 届ける        deliver()          会話に保存 → (声がオンなら)読み上げ → WS の proactive で吹き出し
   5. 記録          log.py             proactive_logs に1行。あとで返事・無視を書き足す
```
用語: **きっかけ(trigger)** = 話す理由。**黙る決まり(gate)** = きっかけがあっても黙る条件の並び。
**presence(様子)** = マスターが今 PC の前にいそうか、の情報。

### 1. きっかけ(`core/sentinel_core/proactive/triggers.py`)
- `find()` が候補 `Candidate` を作る。計算だけで DB にも LLM にも触らない
- 種類と強さ(`PRIORITY`): reminder 100 > plan 80 > day_start 60 > welcome_back / day_end 50 > long_work 30 > follow_up 20 > feeling 10。複数あれば強いものが先
- すべての候補が **key** を持つ(例 `day_start:2026-12-13`、`reminder:<id>`、`long_work:<作業の始まり時刻>`)。**dedupe key** と呼ぶ。今日の `proactive_logs` に同じ key があれば `find()` が落とす。つまり「同じ声かけを二度しない」は、記録を見るだけで実現している(メモリ上のフラグを持たないので、コアを再起動しても守られる)
- 「今日」の区切りは 0 時ではなく静かな時間帯の終わり(朝8時。`day_begin()`)。夜中の1時は前の日の続き

### 2. 黙る決まり(`core/sentinel_core/proactive/gate.py`)
上から見て、当たったところで黙る。`decide()` が返す `Verdict.reason` を画面と記録に出す。

| 順 | 理由(reason) | リマインダー |
|---|---|---|
| 1 | off(声かけオフ・量が「切る」) | 通す |
| 2 | busy(返事を作っている・承認待ち) | 待つ |
| 3〜8 | quiet_hours / after_chat / snoozed / fullscreen / away / hidden | 通す(hidden は予定も) |
| 9 | interval(最短間隔。無視が続くと延びる) | 通す |
| 10 | daily_max / muted / feeling_limit | 通す |

- リマインダーは「マスター自身が頼んだもの」なので、静かな時間帯でも全画面でも通す(`ALWAYS`)
- 量(`VOLUMES`, `proactive/config.py`): 控えめ 120分・1日3回 / ふつう 60分・6回 / 多め 30分・12回 / 切る。初期はふつう
- 静かな時間帯の初期値は 0:00〜8:00(ユーザー決定。歯車で変えられる)

### 無視されたときの扱い
- 声かけのあと `ignore_wait_min`(5分)返事がなければ「無視」(`reaction` が pending → ignored。replied / snoozed もある)
- **指数バックオフ**: 無視が続くたびに最短間隔を 2倍ずつ延ばし、`backoff_max`(4)倍で止める。`interval_minutes()` の `min(2.0**ignored_in_row, backoff_max)`。60分なら 60 → 120 → 240 → 240
- 同じきっかけが今日 2回続けて無視されたら、その日は黙る(`muted`)
- 無視されるとエヴァのさみしさがごく少し上がる(`IGNORED_LONELINESS` = 0.1)が、**言葉では責めない**(ユーザー決定)。LLM に渡す「やってはいけないこと」にも「責める・急かす・長話」を入れてある

### 3. 言葉づくり(`core/sentinel_core/proactive/composer.py`)
- LLM に渡すのは「なぜ今話すのか」の1文と今の時刻、禁止事項だけ。人格や気持ちは既存の `ChatService.quick_line`(触れ合いの一言と同じ道)が添える
- `compose_timeout_s`(15秒)で返らない、または `check_line()` に落ちる(80字超・「マスター」2回以上・太字/箇条書き・合図の繰り返し)と、Pack の決まったセリフ(`proactive/lines.py`)に戻る。どちらを使ったかは `proactive_logs.source`(llm / fixed)
- **言葉を作っている間にマスターが話しかけたら、作った言葉は捨てる**(`tick()` の `_user_turns` の比較、`reason = interrupted`)。会話が先。声かけのせいで返事が割り込まれるのは最悪の体験

### 4. 様子(presence)は3つだけ
- シェル(`app/src-tauri/src/presence.rs`)が返すのは **最後の入力からの秒数(Windows の `GetLastInputInfo`)・前の窓が全画面か・アバター窓が見えているか** だけ
- 全画面は「前の窓が、そのモニターをまるごと覆っている」で判定(`GetForegroundWindow` と `GetMonitorInfoW`)。ボーダーレスのゲームも入る。壁紙(デスクトップ)とシェルの殻は除く
- **前にある窓の名前・タイトルは読まない**。選ばなかった案は「アプリ名で作業内容を当てる」(ゲーム中・仕事中を細かく分けられる)。のぞき見になるのでやめた。3つで足りることは、黙る決まりの表を見れば分かる
- チャット窓 `app/src/features/chat/usePresence.ts` が 30秒ごと(`PRESENCE_INTERVAL_MS`)にシェルへ聞き、そのままコアへ送る。コア側 `PresenceTracker`(`proactive/presence.py`)が「離席 → 戻った」「作業が続いている始まり(`active_since`)」を作る
- 知らせが `presence_stale_min`(3分)届かないと `known=False`(分からない)。このとき `present()` はチャットの時刻で代用する

### 5. リマインダー(`core/sentinel_core/proactive/reminders.py`)
- DB 版24 の `reminders` 表に置く。メモリのタイマーではないので、**アプリを閉じていた間に過ぎたものも次の起動で知らせる**。10分以上遅れていたら(`REMINDER_LATE_MIN`)セリフが `proactive_reminder_late`(「少し過ぎてしまいましたが」系)になる
- ノート 48 の道具の1つ `system.set_reminder`。**LLM に選ばせるのは「今日/明日/明後日」と「HH:MM」の文字だけで、実際の日時の計算は `due_time()` がコードで行う**。小さなモデルは「明後日の7時は何月何日か」を間違えやすい。日を省いたら「過ぎていれば明日」
- 過去の時刻・知らない日の語は `ValueError` にして、道具の失敗として返す

### 設定の置き場所(ノート 27 の考え方)
- 毎日触る値(量・静かな時間帯・全画面で黙る・きっかけごとのオン/オフ・あとでの長さ)→ 歯車の「声かけ」。DB の kv に `proactive.<名前>` で保存(`ProactiveSettings`)
- めったに触らない調整値(間隔・分数・秒数)→ `config/config.default.yaml` の `proactive:`。意味と「こう感じたら」は MAINTENANCE.md「声かけ」節

## やってみる
テスト(Windows PowerShell):
```powershell
core\.venv\Scripts\python.exe -m pytest core\tests\test_proactive.py
```
画面で試す: 開発起動(`core\.venv\Scripts\python.exe scripts\dev.py`)のあと、歯車 → 声かけ → 「声かけを試す」で、きっかけごとのセリフを決まりを通さず1回言わせる(記録には残らない)。

なぜ今黙っているかを見る(MAINTENANCE.md と同じ書き方。開発起動はポート 8765・トークン `dev-token`):
```powershell
$h = @{ "X-Sentinel-Token" = "dev-token" }
Invoke-RestMethod -Uri "http://127.0.0.1:8765/v1/proactive" -Headers $h | ConvertTo-Json -Depth 5
```
- `reason`(黙っている理由)、`next_allowed_at`、`today_count` / `daily_max`、`ignored_in_row`、`recent`(最近の声かけと `source`)が読める
- 配布版(managed)はポート・トークンが毎回変わる(ノート 01)ので、上のままでは通らない。**未確認**(配布版での呼び方は確かめていない)
- curl.exe での呼び方は、ヘッダ名が `X-Sentinel-Token` であることまでは確かめたが、実行はしていない(**未確認**)

## ハマりどころ
1. **長時間作業のきっかけが出ないテスト**。presence を 30分おきに送ったら、`PresenceTracker.update()` が「前の操作から `away_min`(5分)以上あいて操作した = 席を外して戻った」と数え、作業が途切れて `active_since` がやり直しになった。実機は 30秒おきなので起きない形。**`presence_stale_min`(3分)より短い 2分おきに送る**ようテストを直した(知らせの間隔は stale より短い、という実機の前提をテストが破っていた)
2. **Rust の clippy が回せない**。サンドボックスは Linux で GTK が無く Tauri 本体が通らない。Windows 向けのクロスビルドも build script で失敗した。対処: `presence.rs` の `os` モジュールだけを別の小さなクレートに写し、`x86_64-pc-windows-gnu` 向けに clippy を通した。本物の確認は CI(windows-latest)に任せた。つまり Windows の API 呼び出しは、**手元では静的検査までで、実際に動くかは実機・CI 待ち**
3. **ESLint の `react-hooks/set-state-in-effect`**。歯車の `ProactiveSection.tsx` が effect の中で読み込み結果を直接 state に入れていて怒られた。`fetchAll()`(取得だけして値を返す関数)を作り、effect では `.then` で state に入れる形にした

## 確認問題
1. 声かけで LLM が担当するのは何で、担当しないのは何か。その分け方をした理由は?
2. 「同じ声かけを二度しない」は何で実現しているか。コアを再起動しても守られるのはなぜか?
3. 無視が続いたとき、60分の最短間隔は何分まで延びるか。同じきっかけを2回続けて無視されたらどうなるか?
4. シェルがコアへ送る3つの情報は何か。「前にある窓の名前」を送らないのはなぜか?
5. リマインダーの日付計算を LLM に任せず、「今日/明日/明後日」だけ選ばせるのはなぜか。アプリを閉じていた間に過ぎたものはどうなるか?
