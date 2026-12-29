# 配布・入れ方・確かめ方・戻し方（TF1 host-wiring）

状態: 手順は書いたが、**本番の ControlDeck には入れていない**（NOT TESTED on the production Host）。入れるのは Opus が GPU の空きを確かめてから。
手元で確かめたのは、ビルド・署名・署名検証・Host の関数での検証と展開（`_verify_downloaded_artifact`・`_safe_extract`・`_load_package`）まで。

## 0. 前提（入れる前に全部そろえる）
1. ControlDeck に次の 2 つの PR がマージされ、本番がそれを含む版で動いている。
   - **委譲の成果物の受け取り口**（`GET /addon-runtime/{caller}/delegate/{target}/assets/{asset_id}/content`）。これが無いと、SonicForge が作った音を TaleForge が受け取れない（Host の汎用の口が不足していたため、別 PR で足した。物語の話は Host に入れていない）。
   - **trusted-catalog の `tale-forge`**（公開鍵・許可する Host capability）。
2. SonicForge が入っていて有効（0.7.0 以降）。音声生成とCVスタジオに必要な委譲は下記参照。
3. 「作る」または「設定」からCVスタジオで声を作るか、SonicForgeの声を棚に保存する。棚の候補は名前と試聴で選べる。
4. GPU: TaleForge は GPU を借りない。借りるのは SonicForge（音声の生成中だけ）。**本番の LLM が GPU を持っているときは、SonicForge の貸し出しの方針（auto/swap/llm_first）に従って待ちになる**。入れる前に空きを確かめる。

## 1. 作る・署名する（手元・ネットワーク不要）
署名鍵: `~/.config/taleforge/release/publisher-ed25519.pem`（SonicForge の `~/.config/sonicforge/release/publisher-ed25519.pem` と同じ流儀。鍵はリポジトリ・runtime・CI に置かない。公開鍵は ControlDeck の `backend/app/features/trusted-catalog.json` の `tale-forge.publisher_keys`）。鍵を作り直すときは `scripts/sign_release.py keygen --private-key <path>`（既存なら拒否）。

```
cd <TaleForge>
./tf.sh ui-build --check                      # 画面の成果物が最新か
D=<出力先の空きフォルダ（絶対パス）>
<PyInstaller と requirements の入った venv>/bin/python scripts/build_release_bundle.py --version 0.1.0 --output-dir $D
A=$D/control-deck-tale-forge-0.1.0-linux-x86_64.tar.gz
<cryptography の入った venv>/bin/python scripts/sign_release.py sign --artifact $A --version 0.1.0 \
    --private-key ~/.config/taleforge/release/publisher-ed25519.pem
<同>/bin/python scripts/verify_release.py --artifact $A --manifest $A.manifest.json --signature $A.manifest.json.sig \
    --public-key-base64 <catalog の tale-forge.publisher_keys[0]> --version 0.1.0
```
- 版は `addon.json` の `version`・`backend/app.py` の `VERSION`・`--version` の 3 つが一致しないとビルドが止まる。
- ビルドは、出来た実行ファイルの大きさと `doctor`（依存・FFmpeg・画面の存在）の起動を確かめてから tar にする。途中で落ちた壊れた成果物に署名しない。
- 別の公開鍵（SonicForge の鍵）で検証すると失敗することを確認済み。
- Release に載せるファイル: `.tar.gz`・`.tar.gz.sha256`・`.tar.gz.manifest.json`・`.tar.gz.manifest.json.sig`。

## 2. 本番へ入れる（Opus。GPU の空きを確かめてから）
正規の導入は ControlDeck の「機能」画面（`release_metadata_url` は api.github.com 限定なので、GitHub Release を作った後）。**GitHub を通さず手元の成果物を入れる**ときは、ControlDeck の venv から `app.features.release_bundle` の関数を同じ順で通す（検証・展開・切替は本体の関数のまま。取得だけ手元の file）。

```
cd <ControlDeck checkout>/backend   # 本番の checkout で pull しない。別の worktree でよい
# 本番の設定（CONTROL_DECK_CONFIG）のまま流す。
python - <<'PY'
import json, shutil, tempfile
from pathlib import Path
from app.features import release_bundle as rb
from app.addons import registry as addon_registry
from app.addons.schema import load_manifest_file
from app.applications import systemd
spec = json.load(open("app/features/trusted-catalog.json"))["tale-forge"]
a = Path("<$A>"); m = json.loads(Path(str(a) + ".manifest.json").read_text())
rb._verify_downloaded_artifact(a, expected_sha256=m["sha256"], expected_size=m["size_bytes"])
rb._refuse_downgrade("tale-forge", "0.1.0")
root = rb._feature_root("tale-forge"); rb._managed_directory(root, "versions"); versions = root / "versions"
old = (root / "current").resolve() if (root / "current").is_symlink() else None
with tempfile.TemporaryDirectory(prefix=".0.1.0-", dir=versions) as t:
    ex = rb._safe_extract(a, Path(t), max_expanded_bytes=int(spec["max_expanded_bytes"]))
    pkg, ep, addon = rb._load_package(ex, "tale-forge", "0.1.0", spec)
    env = rb._lifecycle_environment("tale-forge", ex)
    rb._run_lifecycle("provisioning", ep, pkg.provision_args, cwd=ex, environment=env, timeout=600)
    rb._run_lifecycle("smoke test", ep, pkg.smoke_args, cwd=ex, environment=env, timeout=120)
    dest = versions / "0.1.0"
    if dest.exists(): shutil.rmtree(dest)
    import os; os.replace(ex, dest)
pkg, ep, addon = rb._load_package(dest, "tale-forge", "0.1.0", spec)
rb._atomic_current(root, dest); rb._write_service("tale-forge", dest, pkg, ep)
ok, err = systemd.restart(rb._unit_name("tale-forge")); assert ok, err
rb._wait_health(str(pkg.health_url))
addon_registry.install(load_manifest_file(addon))     # 最後の manifest の再投影を忘れない
PY
systemctl --user restart control-deck-web.service        # 別プロセスで入れたので、稼働中の Host の schema 等を更新する
```
（上は `release_bundle.install()` の本文を、取得だけ手元の file にしたもの。実際に流す前に、同じ版の `install()` と食い違っていないか読み比べる。）

続けて Host の画面（設定 → Add-on → TaleForge）で:
1. 有効にする。許可する Host capability は manifest の宣言どおり（`context.read theme.read route.open files.pick files.export jobs.read jobs.write notifications.show ai.inference`）。
2. **委譲の許可**: `sonic-forge:agent_tools:sonic.generate.batch` を許可（`POST /addons/tale-forge/enable` の `approved_delegations`、または詳細のエキスパート）。CVスタジオには `sonic.voice.cast`（workflow_executors）、`sonic.voice.list`・`sonic.voice.create`（agent_tools）も必要。録音を使う場合は `audio.capture` を確認。
3. TaleForge の設定（歯車）でナレーターの声を 1 つ決める。

## 3. 確かめる（1 章）
素材: 青空文庫の短い公有の作品（例: 芥川龍之介「蜘蛛の糸」など、著作権が切れて青空文庫に載っているもの。テキスト形式の「ルビあり」を、利用者または Opus が取得して TaleForge の画面から取り込む。本文は repo・ログ・Release に置かない）。

| 確認 | 期待 | 見る場所 |
|---|---|---|
| サービス | `GET http://127.0.0.1:9150/health` が Add-on 契約 2.0 の形（`status: healthy`・`contract_version: "2.0"`・決まった項目だけ）。0.1.0 は ok を返して導入に失敗し、0.1.1 は余分な version を返して Host の health の検査（extra=forbid）に落ちた | `systemctl --user status cdapp-feature-tale-forge.service` |
| 取り込み | 章と「要対応」が出る。ルビは本文に残らない | TaleForge の画面 |
| 冒頭試作と全編 | 冒頭で配役を試聴し、残りを作成。最初から全編を選んでも最後まで進み、章付きM4Bが落とせる | 画面 |
| Host Job | 実行中は Host の Job 一覧に「TaleForge: 作品名」が出て進み、終わりは succeeded（止めると canceled） | Host の Job 一覧 |
| 委譲 | 監査に `addon.delegate`（呼ぶ側 tale-forge→sonic-forge・local_only: true）と `addon.delegated_in`、受け取りの `addon.delegate.asset`。本文は残らない | 監査ログ |
| GPU | 生成の間だけ SonicForge が借り、終わると返る（TaleForge は借りない） | リソースの画面 |
| 外へ出ない | クラウド・外部 TTS への通信なし（Host の egress の記録に TaleForge 由来なし） | 監査・ネットワーク |
| M4B | `ffprobe -show_chapters` で章が並ぶ。`ffmpeg -v error -i x.m4b -f null -` が無エラー | 手元 |
| 資格 | 実行中のトークンは Job 用（introspect で subject が `job:…`）。ユーザーの要求のトークンは Job を開くだけ | Host 監査（`addon.runtime.job.create`） |

失敗の読み方: 画面の名前つきの理由（`not_configured`＝Host 資格なし（Host 経由で開いていない）、`delegation_not_approved`＝委譲の許可なし、`asset_not_delegated`/`http_404`＝Host に受け取りの口が無い版、`audio_*`＝音声の形式）。

## 4. 戻す
- **TaleForge だけ止める・外す**: Host の画面で無効化（委譲の許可は残る）→ 必要なら「削除」。コマンドなら `release_bundle.uninstall("tale-forge", spec)`（サービス停止・unit 削除・Add-on 登録の削除・`current` と `versions` を削除）。作品とデータ（`<ControlDeck data>/feature-data/tale-forge`）は消さない。完全に消すときだけ利用者の確認のうえ手で消す。
- **新しい版を入れて悪かった（2 版目以降）**: `current` を旧版へ張り替え、`_write_service` で unit を書き直して再起動、旧版の manifest を `addon_registry.install` で再投影、`control-deck-web` を再起動。旧版は `versions/` に 2 つまで残る。DB は加法の変更だけなので旧版でも読める。
- **本体の変更（Host の PR）を戻す**: ControlDeck 側は通常のリバート。TaleForge は受け取りの口が無くなると、生成が `asset_not_delegated` 系の名前つきの理由で止まり、すでに作った章の音声と作品は残る。
- 入れた直後に Host が不調なら、先に `systemctl --user stop cdapp-feature-tale-forge.service`（TaleForge は他の機能に依存されていない）。

## 5. 未確認・残り
- 実 Host・実 SonicForge での通し（上の表）は **NOT TESTED**。
- 呼び出し側の識別: 画面から来る要求は Host のプロキシのトークンで来るが、作品・所有者は M0 では単一の `local`（Host の利用者に結んでいない）。複数の利用者で使う前に、`/token/introspect` の `actor_subject` へ結ぶ（ISSUES TF-I09）。
- 長い本: 章ごとに AAC → 結合（本文のテストは合計 150 MiB の元音声・70 章）。数時間の実本での時間と一時ディスクは未実測。
