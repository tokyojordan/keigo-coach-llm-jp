# Keigo Coach · 敬語コーチ

## English

Keigo Coach turns an English or Japanese draft into Japanese suited to a business colleague, a customer, or a friendly customer. Choose the interface language at the top of the screen. Choose **Explanations** separately in the editor or on a saved correction.

Try the [live public demo](https://keigo-coach-382053070940.asia-northeast1.run.app) in your browser (history stays in your browser only), or run the standalone app locally with your own model endpoint below.

### Start the app

1. Install **Python 3.10 or newer** on your computer if needed. [Python downloads](https://www.python.org/downloads/)
2. Download and extract [Keigo-Coach.zip](https://github.com/tokyojordan/keigo-coach-llm-jp/releases/latest/download/Keigo-Coach.zip). On Windows, open **Start Keigo Coach.cmd**. On macOS or Linux, open **Start Keigo Coach.command**. To launch from a terminal in the extracted folder, run `python3 Keigo-Coach.pyz` (Windows: `py -3 Keigo-Coach.pyz`).
3. The launcher prints a local access link and opens the writing desk in your browser at `http://127.0.0.1:8731/`. Keep the launcher open while using the app. Press Ctrl+C in the launcher to quit. If that port is occupied, append `--port 0` to the terminal command to use an available port.

### Connect a model

Open **Models**. Edit the LLM-jp preset or click **Add model**. Enter the model name your server accepts, its OpenAI-compatible API base URL or full chat completions URL, and a bearer API key if required. Select the active profile in Models or in the writing desk.

The preset uses `llm-jp/llm-jp-4.1-33b-thinking` at `http://127.0.0.1:8000/v1`. Model weights and inference software are separate from this app. To serve LLM-jp with vLLM, follow the project's server setup, including its `llmjp4` reasoning parser, and replace the example's 8B model name with the 33B ID above. For a remote server, enter its reachable URL. With Ollama, use `http://127.0.0.1:11434/v1` and the exact installed model tag. [LLM-jp serving guide](https://github.com/llm-jp/llm-jp-4-cookbook#vllm-chat-server) · [33B model card](https://huggingface.co/llm-jp/llm-jp-4.1-33b-thinking)

### Correct and review

- Pick the audience, enter the draft and click **Correct draft**. An optional subject gives the model context. **Try an example** fills in a Japanese practice draft.
- Open a correction in **History**. Choose **Corrected**, **Differences** or **Original**. Differences mark removed and added characters, including in Japanese text without spaces.
- Each result includes explanations in English and Japanese. Switch languages or copy the corrected text with the model offline. **Correct again** opens the original in the writing desk for another pass. A new result gets its own history entry.

### Local data

The app listens on your computer’s loopback address and requires each launch’s random access link to set a session cookie. On a shared server, run Keigo Coach on your own computer and forward only the model port, or pass `--no-browser` and open the printed link locally. Correcting sends the current subject and draft to the selected endpoint. Successful corrections, preferences and model profiles are stored in a local SQLite file. Saved API keys are stored as plaintext in that file with local-user file permissions. The settings screen masks saved keys. Removing a model preserves its existing corrections.

The data folder is `$XDG_DATA_HOME/keigo-coach-jp` (normally `~/.local/share/keigo-coach-jp`) on Linux, `~/Library/Application Support/Keigo Coach JP` on macOS and `%LOCALAPPDATA%\Keigo Coach JP` on Windows. Use `--data-dir PATH` for a different folder. Copy the folder with the app closed to back up both history and settings.

## 日本語

敬語コーチは、日本語または英語の下書きを、相手に合った日本語に整えるアプリです。「社内の同僚」「お客様」「親しいお客様」から選べます。画面上部で表示言語を切り替えられます。解説の言語は、添削画面や履歴で個別に選べます。

ブラウザーだけで試せる[公開デモ](https://keigo-coach-382053070940.asia-northeast1.run.app)（履歴はお使いのブラウザー内にのみ保存）のほか、以下の手順でスタンドアロン版を手元の端末で動かし、独自のモデルに接続できます。

### 起動

1. **Python 3.10 以降**を用意します。[Python のダウンロード](https://www.python.org/downloads/)
2. [Keigo-Coach.zip](https://github.com/tokyojordan/keigo-coach-llm-jp/releases/latest/download/Keigo-Coach.zip) をダウンロードして展開し、Windows では **Start Keigo Coach.cmd**、macOS または Linux では **Start Keigo Coach.command** を開きます。ターミナルから起動する場合は、展開したフォルダーで `python3 Keigo-Coach.pyz`（Windows は `py -3 Keigo-Coach.pyz`）を実行します。
3. 起動ウィンドウにアクセス用リンクが表示され、ブラウザーで `http://127.0.0.1:8731/` が開きます。使用中は起動用のウィンドウを開いたままにします。終了は Ctrl+C です。ポートが使用中の場合は、起動コマンドに `--port 0` を付けると空いているポートを使用できます。

### モデルの設定

「モデル」で初期設定を編集するか、「モデルを追加」を選びます。サーバーで使用するモデル名、OpenAI 互換 API のベース URL またはチャット補完の完全な URL、必要に応じて API キーを入力します。使用するモデルは「モデル」または添削画面から切り替えられます。

初期設定は `llm-jp/llm-jp-4.1-33b-thinking`、接続先は `http://127.0.0.1:8000/v1` です。モデルの重みと推論サーバーは別途用意してください。vLLM を使う場合は、公式の手順に従って `llmjp4` 推論パーサーを設定し、起動例の 8B モデル名を上記の 33B モデル ID に置き換えてください。別の端末で動かす場合は、その端末の接続先を設定します。Ollama の場合は `http://127.0.0.1:11434/v1` とインストール済みのモデルタグを指定します。[LLM-jp のサーバー起動手順](https://github.com/llm-jp/llm-jp-4-cookbook#vllm-chat-server) · [33B モデルカード](https://huggingface.co/llm-jp/llm-jp-4.1-33b-thinking)

### 添削と履歴

- 相手を選び、下書きを入力して「添削する」を押します。件名は任意で、文脈として使われます。「例文を試す」で操作を試せます。
- 「履歴」で文章を選ぶと、「添削後」「差分」「原文」を表示できます。「差分」では削除・追加された文字を確認できます。
- 各履歴には日英両方の解説が保存されます。モデルが停止していても、解説の切り替えや添削後の文章のコピーができます。「もう一度添削」で原文を開いて添削し直すと、結果は新しい履歴として保存されます。

### 保存先

アプリはこの端末内からのみアクセスでき、起動ごとに発行されるアクセス用リンクでセッション Cookie を設定します。共用サーバーを利用する場合は、敬語コーチを手元の端末で動かしてモデルのポートのみ転送するか、`--no-browser` を付けて表示されたリンクを手元のブラウザーで開いてください。添削時に件名と本文を選択した接続先へ送信します。履歴・設定・API キーは端末内の SQLite ファイルに保存されます。API キーは平文で保存され、利用者のファイルアクセス権で保護されます。保存したキーは設定画面でマスクされます。モデルを削除した後も過去の添削は閲覧できます。

Linux の保存先は `$XDG_DATA_HOME/keigo-coach-jp`（通常は `~/.local/share/keigo-coach-jp`）、macOS は `~/Library/Application Support/Keigo Coach JP`、Windows は `%LOCALAPPDATA%\Keigo Coach JP` です。`--data-dir PATH` で変更できます。バックアップする場合は、アプリを閉じてからフォルダーをコピーしてください。

## From source · ソースから実行

Run these commands in the project folder (`source/` inside the distribution). プロジェクトのフォルダー（配布版では `source/`）で実行してください。

```sh
python3 -m keigo_desk
python3 -m unittest discover -s tests
python3 scripts/package.py
```

In a Python virtual environment, `python -m pip install .` installs the `keigo-coach-jp` command. The application uses the Python standard library. The build script creates the shareable app in `dist/`. For a stateless hosted demo (browser-only history and server-side API keys via `LLMJP_API_KEY` or `NVIDIA_API_KEY`), run `python3 -m keigo_desk --public-demo` or deploy with `Dockerfile` / `scripts/deploy_cloud_run.sh`.

Python の仮想環境で `python -m pip install .` を実行すると、`keigo-coach-jp` コマンドを使用できます。アプリの実行に使用するのは Python 標準ライブラリのみです。ビルドスクリプトは配布用のアプリを `dist/` に作成します。ステートレスな公開デモ（履歴をブラウザー内にのみ保存し、サーバー側環境変数 `LLMJP_API_KEY` または `NVIDIA_API_KEY` を使用）として動かす場合は、`python3 -m keigo_desk --public-demo` または `Dockerfile` / `scripts/deploy_cloud_run.sh` を使用してください。
