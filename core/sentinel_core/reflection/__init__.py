"""夜の振り返り(ADR 0129)。

エヴァが夜にその日の会話を読み返し、記憶を片付け、人格のぶれを測って翌日の申し送りにし、
LoRA の学習データの候補を貯め、自分の言葉で3行の振り返りを残す。
本体は service.py の ReflectionService。手順ごとの中身は gather / measure / notes / lora / diary。
"""
