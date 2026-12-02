# Running the lab on Windows (WSL2)

The scripts are bash, so on Windows everything runs inside Ubuntu on WSL2, with Docker Desktop
providing Docker.

## 1. Install Ubuntu on WSL2

In PowerShell:

```powershell
wsl -l -v                  # if only docker-desktop is listed, Ubuntu isn't installed yet
wsl --install -d Ubuntu    # create a username and password when asked
```

## 2. Connect Docker Desktop to Ubuntu

Docker Desktop > Settings > Resources > WSL Integration > turn on **Ubuntu** > Apply & Restart.

## 3. Give WSL enough memory

WSL takes half your RAM by default. The lab needs about 10 GiB inside WSL.
In Ubuntu (replace `<you>` with your Windows user name):

```bash
sudo usermod -aG docker $USER

cat > /mnt/c/Users/<you>/.wslconfig << 'EOF'
[wsl2]
memory=11GB
swap=4GB

[experimental]
autoMemoryReclaim=gradual
EOF

wsl.exe --shutdown    # then restart Docker Desktop and open Ubuntu again
```

Check it:

```bash
free -h                                # ~10 GiB
docker info | grep -i "total memory"   # ~10.7 GiB
```

## 4. Install the tools (in Ubuntu)

Download kind into `/tmp`: the repo has a `kind/` folder, so `curl -o ./kind` inside it fails.

```bash
curl -Lo /tmp/kind https://github.com/kubernetes-sigs/kind/releases/download/v0.33.0/kind-linux-amd64
chmod +x /tmp/kind && sudo mv /tmp/kind /usr/local/bin/kind

cd /tmp
curl -LO "https://dl.k8s.io/release/$(curl -Ls https://dl.k8s.io/release/stable.txt)/bin/linux/amd64/kubectl"
chmod +x kubectl && sudo mv kubectl /usr/local/bin/kubectl
cd -

sudo apt update && sudo apt install -y python3-venv python3-pip make unzip
```

## Things that tripped us up

- `PS C:\...` is PowerShell, `you@host:~$` is Ubuntu. Run the lab in Ubuntu. Typing `wsl` in
  PowerShell drops you into Ubuntu.
- Run `wsl --shutdown` from PowerShell, or `wsl.exe --shutdown` from Ubuntu.
- Every new Ubuntu window needs `source .venv/bin/activate` before `python` works.
- Task Manager shows `VmmemWSL` using 70 to 80% of RAM while the lab runs. That's the 11 GB cap at
  work, not a leak.
- The WSL disk grows on your `C:` drive. Keep about 15 GB free for the 500k dataset and index.
- Set Windows sleep to "Never" (and keep a laptop plugged in) while the grid runs.
