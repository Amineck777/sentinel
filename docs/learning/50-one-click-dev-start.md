# 50 ワンクリック開発起動

## 一言で
`start-dev.bat` をダブルクリックすると、最新の取り込み → 依存の確認 → コア起動 → デスクトップアプリ起動までが一度に済む。
中身は `scripts/start_dev.py`。`.bat` は「venv があれば Python を呼ぶ」だけの薄い入口にして、判断は Python 側に寄せた。

注意: Windows 実機の `tauri dev` とコアの別ウィンドウは**まだ確かめていない**。確かめたのはクラウド(Linux)の `--no-pull --browser` まで。

## 背景
- 開発のたびに「git pull → pip install → npm install → コア起動 → tauri dev」を別々の窓で打っていた。手順が多く、依存の入れ忘れで動かないこともあった
- 毎回 `npm install` をすると数十秒かかる。かといって一切やらないと、依存が変わったときに壊れる。「変わったときだけ」やりたい
- 将来は配布 exe と自動更新に進みたいが、まずは開発機で楽に起動できる段階 1 だけを作った(次の段階は `FUTURE_IDEAS.md`「起動・配布・更新」)

## しくみ

```
start-dev.bat
  └ core\.venv の python で scripts\start_dev.py %*
        1. git pull --ff-only          (--no-pull で飛ばす)
        2. 依存の指紋を比べて、違えば pip / npm install   (--no-install で飛ばす)
        3. Ollama が止まっていれば ollama serve を裏で起動(--no-ollama で飛ばす)
        4. 5173 が使用中なら止める
        5. コア(8765)を起動して、開くまで最大60秒待つ
        6. この窓で npm run tauri dev(--browser なら npm run dev)
        7. 終わったらコアを止める
```

### なぜ Python に寄せたか
- bat は条件分岐やエラー処理が書きにくく、**テストもできない**
- Python なら Windows とクラウドで同じものが動く。依存判定を単体テストできる(`core/tests/test_start_dev.py`)
- bat に残したのは、venv が無いときの案内(`pause` で窓が閉じないようにする)と、引数をそのまま渡す `%*` だけ

### 依存の「指紋」
- `fingerprint`: `pyproject.toml`、`package.json`、`package-lock.json` の中身から sha256 を作る。ファイルが無いことも指紋に含める
- 指紋は `core/.venv/.sentinel-deps` と `app/node_modules/.sentinel-deps` に置く。どちらも `.gitignore` 済みで、**フォルダを消せば指紋も消えて自然に入れ直し**になる。別の置き場を作らず済んだのが利点
- `needs_install`: 指紋ファイルが無い、または前回と違えば入れ直し。入れ直しが成功した後で `write_stamp`(失敗したら書かないので、次回また試す)
- 更新日時でなく中身で見るのは、git pull で日時が変わっても中身が同じなら入れ直したくないため

### git pull は `--ff-only`
- 早送りできるときだけ取り込む。手元にコミットや衝突があると**勝手にマージせず止まる**
- 手元の変更のまま試したいときは `--no-pull`

### コアは `dev.py` を通さず直接起動
- `python -m sentinel_core --dev`(固定 8765 / dev-token)を直接呼ぶ
- `scripts/dev.py` を挟むと、止めるときに dev.py だけが終わって**孫プロセス(コア本体)が残る**ため
- Windows では `CREATE_NEW_CONSOLE` で別ウィンドウにする。コアとアプリのログが混ざらない。他の OS では旗は 0
- 8765 が最初から開いていれば、それを使う(起動しない・止めない)
- 60 秒待っても開かなければ警告して先へ進む。アプリは後からつなぎ直せる(ノート 29)

### 改行コード
- `.gitattributes` に `*.bat text eol=crlf`。cmd は LF だけの `.bat` だと、ラベルや行の途中で誤動作することがある
- 日本語の `echo` が化けないよう、先頭で `chcp 65001`(UTF-8 にする)

## やってみる
Windows PowerShell で、リポジトリ直下で1行ずつ。

```
.\start-dev.bat
.\start-dev.bat --no-pull
.\start-dev.bat --browser --no-pull
core\.venv\Scripts\python.exe -m pytest core\tests\test_start_dev.py
```

- 2回目以降は「コアの依存は前回のまま」と出て、入れ直しを飛ばすはず
- 指紋を消して入れ直しを見る: `Remove-Item core\.venv\.sentinel-deps`

## ハマりどころ
- **`Port 5173 is already in use` で tauri dev が止まる**: 前の vite が残っていたのが原因。実行前に `port_open(5173)` で調べ、使用中なら先に案内して終わる
- **止めてもコアが残る**: dev.py 経由だと孫プロセスに terminate が届かない。直接起動にして `proc.terminate()` が本体に効くようにした(10 秒待っても終わらなければ `kill`)
- **npm が見つからない**: Windows の npm は実体が `npm.cmd`。`shutil.which("npm")` で実体名を引けば `shell=True` を使わずに済む
- **Ollama が無くても止めない**: エヴァと話さないなら要らないので、見つからなければ警告だけにした
- **Ollama は「自分で起動した分だけ」止める**(2026-12-13 追加): 止まっていれば `ollama serve` を窓なし(CREATE_NO_WINDOW)で起動し、終わりに止める。もとから動いていた Ollama(タスクトレイの常駐など)は触らない。`start_ollama` が「起動しなかった」ときは None を返し、`stop` は None を何もしないので、この区別が1か所で済む
- コアが起動に失敗して `sys.exit` しても、コアの起動を `try` の中に置いたので `finally` で Ollama は止まる(`SystemExit` も例外なので finally は走る)
- `OLLAMA_HOST`(例: `127.0.0.1:11500`)でポートを変えている場合は、その番号を見る(`ollama_port`)
- **未確認**: Windows での別ウィンドウ表示、`tauri dev` 終了時にコアが確実に止まるか。クラウドでは `--no-pull --browser` で、入れ直し → コア準備完了 → vite 起動と、2回目に指紋一致で飛ばすところまで確認済み

## 確認問題
1. `start-dev.bat` の中身を Python に寄せた理由を2つ挙げよ。
2. 依存の指紋はどこに置かれ、なぜそこだと「消せば入れ直し」になるか。
3. `git pull` に `--ff-only` を付ける理由と、手元の変更のまま試すときの引数は何か。
4. コアを `scripts/dev.py` 経由にしないのはなぜか。
5. コアが 60 秒以内に開かなかったとき、なぜアプリを先に起動してよいか。
