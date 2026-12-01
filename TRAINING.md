# MOSS LoRA: PCから送信 → RunPodで自動学習

画像・キャプション・学習設定が入ったファイルから、環境準備・Pre-Cache・学習・LoRA保存まで自動で進みます。

## ターミナルを使わずに学習する

使っているGPUテンプレートのイメージ、環境変数、HTTP 8888、`/workspace` のボリューム設定を引き継ぎ、学習用の **Private** テンプレートを作ります。新しいPodの **Container Start Command** には、次のいずれかのファイルの中身を貼ります。

- **このジョブをDeployと同時に始める** — PCで送信を準備すると、検証レポートと同じ場所に `<ジョブ名>_private_start.txt` ができます。これには使い切り受信コードが入ります。受信完了までPCを起動・接続したままにしてください。受信したファイルはボリュームに残り、同じボリュームの再起動時は再送不要です。
- **今後いろいろなキャラに使う** — [共通の起動コマンド](runpod-train-command.txt)を一度保存します。PCで `Send-Dataset.ps1 -PrepareOnly` を使うと出力先の `LoRA-inbox` にアップロード用のファイルができます。Podの **Connect → 8888 → LoRA-inbox** にそのファイルを丸ごとアップロードします。ファイル名のSHA256と中身が一致すると学習が始まります。同じボリュームに事前に置いたファイルも起動時に検出します。

学習モードの進捗は8888から `moss-training/jobs/<ジョブ名>/train.log`、完成品は `moss-training/outputs/` で確認できます。受信・アップロード完了後はブラウザーを閉じられます。中断したジョブは同じボリュームの学習用Podを起動すると、保存済みの再開情報を使います。完成済みジョブは再学習しません。

RunPodの **Logs** に `JupyterLab ready` が表示されたら **Connect → 8888** から開きます。イメージにJupyterLabがない場合は初回に専用環境へインストールします。起動時のログイン設定は [RunPodの設定](RUNPOD.md) を参照してください。

以下は起動済みの生成Podなどで、手動で学習に切り替える場合の手順です。

## RunPodの準備

- 生成用と同じ、CUDA版PyTorch 2.9以上・Python 3.12以上のGPU Podを使用します。
- `/workspace` は100GB、RAMは64GBを目安にします。モデルのダウンロード前に空き容量を確認します。
- 学習はMOSS-Image BaseのNF4、テキストエンコーダーはBF16＋CPUオフロードです。GPUごとの速度・最大解像度は未計測です。
- 学習開始時に空きVRAMが64 GiB以上、バッチ1、学習解像度1024以下なら、中間結果をGPUに保持して逆伝播時の再計算を省きます。対象は画像枚数によらず自動判定し、選択結果を `train.log` に記録します。GPUメモリ不足の場合は保存状態を検証し、直近の保存地点（初回保存前なら先頭）から省メモリ方式で一度だけ再試行します。
- 学習にWebポートは不要です。iPhoneから操作する場合はJupyterLabの8888を使えます。
- 生成サーバーが起動している場合は、生成が終わってから停止してください。ブラウザの画面を閉じるだけではサーバーは停止しません。既存のGPU処理があれば学習は `WAITING` になります。
- `HF_TOKEN` はPodの既存の環境変数を使用します。転送ファイルには含めません。

このrepoをまだ取得していなければ:

```bash
cd /workspace && git clone https://github.com/grawthings-beep/MossImage.git
```

取得済みなら、ジョブが動いていないときに更新します:

```bash
cd /workspace/MossImage && git pull --ff-only
```

同じPodを生成から学習へ切り替える場合、生成が完了してから次を実行します。この保存先を使う生成サーバーだけを停止します。

```bash
bash /workspace/MossImage/background.sh --stop
```

学習が終わったら `bash /workspace/MossImage/background.sh` で生成を再開できます。

`start.sh` は画像生成用です。学習だけの場合、起動する必要はありません。学習用環境は最初のジョブで自動準備します。`runpodctl receive` がなければ、x86_64のPodでは固定版2.14.0をSHA256検証付きで取得します。

Podに `torchvision` がない場合は、既存のPyTorch・CUDAに対応する公式バイナリだけを学習用venvに追加します（例: torch 2.9.1+cu128 → torchvision 0.24.1+cu128）。`--no-deps` でPyTorchの入れ替えを防ぎ、画像変換とCPU拡張を実行してから学習のインポート・CUDA検査へ進みます。既存のtorchvisionが壊れている場合や対応表にない組み合わせは、自動で置き換えず停止します。以前の `No module named 'torchvision'` で止まったジョブは、repo更新後に `resume` で再開できます。データセットの再送は不要です。

## PC側: データセットをまとめて送る

PCにPython 3.12以上と `runpodctl.exe` が必要です。既存のAnima用 `runpodctl.exe` を使えます。送信前にPodで上のrepo準備を済ませてください。

repo内のPowerShellで、データセットの場所・ジョブ名・トリガーを指定します。この例のパスは手元のフォルダに置き換えてください。

```powershell
.\training\Send-Dataset.ps1 -Dataset 'C:\datasets\my_character\train' -Name my_character -Trigger mych4r
```

送信準備だけなら末尾に `-PrepareOnly`。Pythonの場所を指定する場合は `-Python 'C:\path\to\python.exe'`、runpodctlの場所は `-Runpodctl 'C:\path\to\runpodctl.exe'`。学習設定を変える場合は、`training/recipe.json` をコピーして編集し、`-Recipe 'C:\path\to\recipe.json'` を指定します。

通常実行すると送信プロセスが裏で待機し、結果の **`command` に実際の受信コードとSHA256を含む1行**が出ます。その行をRunPodのターミナルに貼ります。受信が済むまで送信元PCを起動・接続したままにしてください。

**`WORKER_PID=...` が表示されたら、受信から先はバックグラウンド処理です。Safariを離れたり、ターミナルを閉じても続きます。PodのStop/Terminateでは止まります。**

コードは使い切りです。送信済みのコードを再利用しません。送信に失敗した場合は送信ログを確認し、新たに送るときだけ `-NewTransfer` を指定します。同じ送信プロセスがまだ生きていれば、そのコードを再利用します。

## 途中経過・再開

以下の `my_character` は送ったジョブ名です。

```bash
bash /workspace/MossImage/train.sh logs my_character
```

ログ表示中のCtrl+Cは表示だけを止めます。状態だけを見る場合:

```bash
bash /workspace/MossImage/train.sh status my_character
```

失敗・Pod再起動後に再開する場合:

```bash
bash /workspace/MossImage/train.sh resume my_character
```

受信済みなら再送不要です。検証済みキャッシュと保存済み学習状態を使います。再開は最後に保存されたstepからで、中断時点と完全に同一の乱数状態を再現するものではありません。完成済みなら再学習・上書きしません。

状態は `RECEIVING → QUEUED/WAITING → SETTING_UP → PRECACHE → TRAINING → COMPLETE`。失敗時は `FAILED` に理由を記録して止まり、自動で繰り返しません。

## 保存先

| 内容 | 場所 |
|---|---|
| 完成LoRA | `/workspace/moss-training/outputs/mossimage_lora_my_character.safetensors` |
| ログ・状態 | `/workspace/moss-training/jobs/my_character/train.log` / `status.json` |
| 受信した画像とキャプション | `/workspace/moss-training/jobs/my_character/train/` |
| 学習設定 | `/workspace/moss-training/jobs/my_character/settings/` |
| 途中LoRA・再開用状態 | `/workspace/moss-training/jobs/my_character/Outputs/mossimage_lora_output_my_character/` |
| 共有モデルとvenv | `/workspace/moss-training/Models/` / `venvs/` |

完成LoRAはComfyUIの `models/loras/` に置いて使用できます。自動でHugging Faceへアップロードしたり、生成用LoRAを置き換えたり、Podを停止したりはしません。

## 既定の学習設定

前回のマリアン：クイーンの保存済み学習メタデータに合わせた出発点です。別キャラの品質を保証する設定ではありません。

| 設定 | 値 |
|---|---|
| Base | MOSS-Image Base / NF4 |
| Text Encoder | BF16 CPU offload |
| 解像度 | 面積1024×1024、縦横比bucket、最大辺1536、16px単位 |
| Steps / 保存間隔 | 2000 / 250 |
| Rank / Alpha | 16 / 16 |
| LR / Scheduler | 0.0001 / constant |
| Batch / Grad accumulation | 1 / 1 |
| Optimizer / timestep sampling | AdamW / MOSS方式 |
| Seed | 42 |

`constant` では上流実装上warmupが無効です。設定ファイルの100は前回の保存値を残しています。Animaのrank32/alpha1/repeat/epoch設定は流用していません。

入力は通常のキャラクターLoRA用です。PNG/JPG/JPEG/WebPと対応するUTF-8の `.txt` を同じ階層に置き、各captionにトリガーを含めます。既存の画像やcaptionは改変しません。編集LoRA用before/afterペアや動画は対象外です。

## 実装と検証範囲

- [AcademiaSD LoRAlab](https://github.com/AcademiaSD/AcademiaSD_LoRAlab-TrainerStudio)の固定コミットのスクリプトを取得。各ソースのSHA256を検証し、キャラごとに独立したフォルダで実行します。
- モデルも固定リビジョンで取得。生成用のComfyUI環境と別venvを使い、PodのCUDA PyTorch系パッケージは制約で保護します。
- 学習前にCUDA BF16演算、bitsandbytesのNF4 forward/backward、画像デコード、キャッシュ形状を実際に検査します。
- 送受信時のチェックサム・画像caption対応・トリガー確認、展開先の逸脱防止、二重起動防止、完成ファイルのstep/キャラ/形式検証を行います。
- ローカル検証とGPUでの実学習の確認は分けて記録しています。詳細は [VALIDATION.md](VALIDATION.md)。
