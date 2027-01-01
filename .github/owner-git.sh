#!/usr/bin/env bash
# Source this file in each publishing step. Authentication lasts for this step only.
set -eo pipefail
: "${GH_TOKEN:?Set the PUSH_TOKEN repository secret}"
expected=mohabdelkarim/free-model-pulse
[[ "$GITHUB_REPOSITORY" == "$expected" && "$GITHUB_REF" == refs/heads/main ]]
[[ "$(git branch --show-current)" == main ]]
[[ "$(git remote get-url origin)" == "https://github.com/$expected" || "$(git remote get-url origin)" == "https://github.com/$expected.git" ]]
remote=$(git remote get-url --push --all origin)
[[ "${remote%.git}" == "https://github.com/$expected" ]]
login=$(gh api user --jq .login)
[[ "$login" == mohabdelkarim ]]
email=$(gh api user/emails --jq '.[] | select(.primary and .verified) | .email')
[[ -n "$email" && "$email" != *$'\n'* ]]
git config --local user.name MOHAbdelkarim
git config --local user.email "$email"
for role in AUTHOR COMMITTER; do
  ident=$(git var "GIT_${role}_IDENT")
  [[ "$ident" == "MOHAbdelkarim <$email> "* ]]
done

# Clear inherited helpers and authenticate HTTPS Git operations through gh.
export GIT_CONFIG_COUNT=2 GIT_TERMINAL_PROMPT=0
export GIT_CONFIG_KEY_0=credential.helper GIT_CONFIG_VALUE_0=''
export GIT_CONFIG_KEY_1=credential.https://github.com.helper
export GIT_CONFIG_VALUE_1='!gh auth git-credential'
unset email ident
