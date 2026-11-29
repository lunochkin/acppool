# The README's demo: the example board with a real Claude worker. Run from the repository's root:
#     vhs docs/demo.tape
# It needs examples/acp installed (npm install there) and Claude Code signed in.

Output docs/demo.gif
Require python3

Set Shell "bash"
Set FontSize 15
Set Width 1300
Set Height 800
Set Padding 24
Set Theme "GitHub Dark"
Set TypingSpeed 25ms
Set WaitTimeout 150s

Hide
Type "export PS1='$ '; pkill -f examples/agentd.py; rm -rf examples/.board /tmp/demo; mkdir /tmp/demo; clear" Enter
Sleep 1s
Show

Type "python3 examples/board.py" Enter
Wait+Screen /Ctrl-D to leave/
Type "join claude /tmp/demo ada" Enter
Wait+Screen /ada joined/
Sleep 3s
Type "give ada Write hello.py that greets me. Use the ask tool to ask me which language I want: English or French. Then sleep 8 seconds and run it." Enter
Wait+Screen /ada asks/
Wait+Screen /ada ends its turn/
Sleep 2s
Type "answer ada 1 French" Enter
Wait+Screen /ada > Bash/
Sleep 1s
Ctrl+D
Sleep 1s
Type "# the board is gone; ada's turn goes on under the supervisor" Enter
Sleep 4s
Type "python3 examples/board.py" Enter
Wait+Screen /< Bonjour/
Sleep 3s
Type "who" Enter
Sleep 5s
