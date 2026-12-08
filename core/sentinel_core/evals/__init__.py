"""評価セットと人格の一貫性テスト(設計案 v0.1、2026-12-08 に悠斗が OK)。

キャラの人格が「変更のたびにぶれていないか」を数字で確かめる道具。
- cases.py : ケース(質問と期待)の読み込みと検査
- rules.py : 口調のルール判定(character.yaml の style: と evals/rules.yaml から)
- runner.py: モデルにケースを投げて返事を集め、判定する(PR1 は raw モード = Ollama に直接)
- report.py: 結果を Markdown の表にする

エヴァのような私的な人格のケースは Pack の evals/ に置き、git には入れない。
"""
