#!/usr/bin/env bash
# Push the Deandos manager and website to GitHub over SSH.
# Run this in your Konsole (it may ask for your SSH key passphrase).
#
#   ~/deandos-manager/scripts/push_to_github.sh            # full run
#   ~/deandos-manager/scripts/push_to_github.sh --dry-run  # checks only, pushes nothing
set -euo pipefail

DRY_RUN=0
[[ "${1:-}" == "--dry-run" ]] && DRY_RUN=1

MANAGER_DIR="$HOME/deandos-manager"
WEBSITE_DIR="$HOME/deandos-openpeeps"
MANAGER_REMOTE="git@github.com:deandosbenny/deandos_manager.git"
WEBSITE_REMOTE="git@github.com:deandosbenny/deandos_website.git"
GIT_NAME="Dean"
GIT_EMAIL="268642982+deandosbenny@users.noreply.github.com"
MAX_FILE_MB=5

bold() { printf '\n\033[1m%s\033[0m\n' "$*"; }
warn() { printf '\033[33m! %s\033[0m\n' "$*"; }
fail() { printf '\033[31m✗ %s\033[0m\n' "$*"; exit 1; }
ok()   { printf '\033[32m✓ %s\033[0m\n' "$*"; }

confirm() {
  local prompt="$1" answer
  read -r -p "$prompt [y/N] " answer
  [[ "$answer" == "y" || "$answer" == "Y" ]]
}

check_repo() {
  local dir="$1" expected_remote="$2"
  [[ -d "$dir/.git" ]] || fail "Not a git repository: $dir"
  local remote
  remote=$(git -C "$dir" remote get-url origin 2>/dev/null || true)
  [[ "$remote" == "$expected_remote" ]] || fail "$dir origin is '$remote', expected '$expected_remote'"
  git -C "$dir" config user.name "$GIT_NAME"
  git -C "$dir" config user.email "$GIT_EMAIL"
  ok "$(basename "$dir"): origin is $expected_remote"
}

scan_for_secrets() {
  local dir="$1" hits
  hits=$(git -C "$dir" grep -n -I -E -i \
    'BEGIN (RSA|OPENSSH|EC|DSA) PRIVATE KEY|password *[:=] *[^ ]{6,}|api[_-]?key *[:=] *[A-Za-z0-9]{12,}|token *[:=] *[A-Za-z0-9_\-]{20,}' \
    -- . ':!*.lock' 2>/dev/null || true)
  if [[ -n "$hits" ]]; then
    warn "Possible secrets found in $(basename "$dir"):"
    echo "$hits" | head -10
    confirm "These look like secrets. Push anyway?" || fail "Stopped. Remove the secret and run again."
  else
    ok "$(basename "$dir"): no obvious secrets in tracked files"
  fi
}

large_files() {
  local dir="$1" big
  big=$(git -C "$dir" ls-files -z | xargs -0 -I{} find "$dir/{}" -size +"${MAX_FILE_MB}"M 2>/dev/null || true)
  if [[ -n "$big" ]]; then
    warn "Files larger than ${MAX_FILE_MB} MB in $(basename "$dir"):"
    echo "$big"
    confirm "Push these large files anyway?" || fail "Stopped. Compress them or move them out of the repo."
  else
    ok "$(basename "$dir"): no files over ${MAX_FILE_MB} MB"
  fi
}

summarize() {
  local dir="$1" branch="$2" remote_ref="$3"
  bold "Summary for $(basename "$dir") — branch '$branch'"
  git -C "$dir" log -1 --format='  Latest commit: %h %s (%an, %ad)' "$branch"
  if git -C "$dir" rev-parse --verify -q "$remote_ref" >/dev/null; then
    local n
    n=$(git -C "$dir" rev-list --count "$remote_ref..$branch")
    echo "  Commits not yet on GitHub: $n"
    git -C "$dir" log --oneline "$remote_ref..$branch" | sed 's/^/    /' | head -20
  else
    echo "  Branch is not on GitHub yet: every commit will be pushed."
  fi
  echo "  Files changed since last push (summary):"
  git -C "$dir" diff --stat "$remote_ref" "$branch" 2>/dev/null | tail -1 | sed 's/^/    /' || echo "    (new branch)"
  local dirty
  dirty=$(git -C "$dir" status --porcelain | wc -l)
  if [[ "$dirty" -gt 0 ]]; then
    warn "$dirty uncommitted change(s) in $(basename "$dir") will NOT be pushed:"
    git -C "$dir" status --short | head -10 | sed 's/^/    /'
    if confirm "Commit them now before pushing?"; then
      read -r -p "  Commit message: " msg
      git -C "$dir" add -A
      git -C "$dir" commit -m "${msg:-Update from Deandos Manager}"
    fi
  fi
}

ssh_check() {
  bold "GitHub SSH check"
  local out
  out=$(ssh -o StrictHostKeyChecking=accept-new -T git@github.com 2>&1 || true)
  echo "  $out"
  if echo "$out" | grep -q "successfully authenticated"; then
    ok "SSH login to GitHub works"
  else
    fail "SSH login failed. Run 'ssh-add' (enter your key passphrase) and try again."
  fi
}

bold "Deandos GitHub publish"
[[ "$DRY_RUN" == 1 ]] && warn "Dry run: nothing will be pushed."

[[ "${SKIP_SSH_CHECK:-0}" == 1 ]] || ssh_check
check_repo "$MANAGER_DIR" "$MANAGER_REMOTE"
check_repo "$WEBSITE_DIR" "$WEBSITE_REMOTE"
scan_for_secrets "$MANAGER_DIR"
scan_for_secrets "$WEBSITE_DIR"
large_files "$MANAGER_DIR"
large_files "$WEBSITE_DIR"

git -C "$MANAGER_DIR" fetch -q origin 2>/dev/null || true
git -C "$WEBSITE_DIR" fetch -q origin 2>/dev/null || true

summarize "$MANAGER_DIR" main origin/main
summarize "$WEBSITE_DIR" openpeeps-redesign origin/openpeeps-redesign

bold "What will happen"
echo "  1. Deandos Manager  →  $MANAGER_REMOTE  branch main  (normal push)"
echo "  2. Website          →  $WEBSITE_REMOTE  branch openpeeps-redesign  (normal push)"
echo "  3. Website          →  same repo, branch main  (REPLACES the old website on GitHub)"
echo "     The old main is backed up locally at ~/deandos-project and will be overwritten."

if [[ "$DRY_RUN" == 1 ]]; then
  bold "Dry run complete. Nothing was pushed."
  exit 0
fi

confirm "Continue with these pushes?" || fail "Cancelled. Nothing was pushed."

bold "Pushing Deandos Manager"
git -C "$MANAGER_DIR" push -u origin main
ok "Manager pushed"

bold "Pushing website branch openpeeps-redesign"
git -C "$WEBSITE_DIR" push -u origin openpeeps-redesign
ok "Website branch pushed"

bold "Replacing the old website on main"
read -r -p "  Type OVERWRITE to replace the old main branch: " typed
[[ "$typed" == "OVERWRITE" ]] || fail "Not replaced. The website branch is on GitHub as openpeeps-redesign."
git -C "$WEBSITE_DIR" push --force origin openpeeps-redesign:main
ok "Website main replaced"

bold "Verifying GitHub"
for pair in "$MANAGER_REMOTE main $MANAGER_DIR" "$WEBSITE_REMOTE main $WEBSITE_DIR" "$WEBSITE_REMOTE openpeeps-redesign $WEBSITE_DIR"; do
  set -- $pair
  remote_hash=$(git ls-remote "$1" "refs/heads/$2" | cut -f1)
  local_hash=$(git -C "$3" rev-parse "$( [[ "$2" == main && "$3" == "$WEBSITE_DIR" ]] && echo openpeeps-redesign || echo "$2")")
  if [[ "$remote_hash" == "$local_hash" ]]; then
    ok "$2 on $(basename "${1%.git}") matches local (${remote_hash:0:7})"
  else
    warn "$2 on $(basename "${1%.git}") differs from local — check manually"
  fi
done
bold "Done."
