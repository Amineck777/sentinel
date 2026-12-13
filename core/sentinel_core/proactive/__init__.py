"""エヴァから話しかける機能(proactive talk。ADR 0124)。

いつ話すかはコードの決まりで決め、LLM は言葉を作るときだけ使う(設計書 v0.1)。
- config.py   調整値(config.yaml の proactive:)と、歯車で変える設定(kv)
- presence.py マスターの様子(操作の有無・全画面・アバター窓)を覚える係
- triggers.py きっかけ探し(「なぜ今話すのか」の候補を作る。計算だけ)
- gate.py     黙る決まり・回数と間隔(候補から1つ選ぶか、黙る理由を返す。計算だけ)
- log.py      声かけの記録(proactive_logs)と、返事・無視・「あとで」の反応
- lines.py    決まったセリフ(Pack の lines: で上書きできる)
- service.py  見回りの係(30秒ごと)。上の部品をつないで、話すと決めたら届ける
"""
