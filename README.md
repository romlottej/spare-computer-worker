# spare-computer-worker

Put `offload.py` in front of a slow command and it runs on your other computer, for example the old laptop in the corner.

    $ offload.py ffmpeg -i in.mov -crf 18 out.mp4
    [offload] running on me@laptop

Output and exit code come back as if the command had run here. If the laptop is off, it does run here.

It is one Python file with no packages. Nothing runs in the background on either computer.

## What it takes care of

- **The laptop is off:** the command runs on this computer.
- **The laptop disappears halfway:** it stops the job by itself after 30 seconds of silence. Then this computer starts it again, so two computers never write the same file.
- **You press Ctrl+C:** the job stops on the laptop too.
- **Two jobs at once:** the second one waits for its turn.
- **A job eats all the memory:** with a limit set, only that job is stopped and not the whole computer.

## What you need

- Linux on both computers, with Python 3.9 or newer
- `ssh` to the other computer with a key, without typing a password
- a folder both can write to, at the **same path** on both, for example over NFS or SSHFS
- the programs you want to run installed on both

## Set it up

1. Copy `offload.py` to the home folder of the other computer, and anywhere you like on this one.
2. Create `~/.config/offload.json` on this computer:

       {
         "helper": "me@laptop",
         "shared": "/mnt/share",
         "memory_helper": "5G",
         "memory_here": "3G",
         "keep_here": [["blender", "-a"]]
       }

3. Run `offload.py --check`.

Only `helper` and `shared` are needed. The memory limits use systemd. `keep_here` is for jobs that are faster on this computer: the program name, then words that must be in the command.

Commands started outside the shared folder always run here, because the other computer could not see the files.

## Good to know

- The job gets no keyboard input, so it cannot ask you anything.
- Errors and normal output arrive together in one stream.
- After a lost connection the job starts from the beginning.
- `OFFLOAD_LABEL="Holiday video"` gives the job a name.

The other computer notes the current job in `~/.local/state/offload`. If the command prints something like `120/600`, the progress is noted too. [claude-code-status-screen](https://github.com/romlottej/claude-code-status-screen) can show it.

Tested on two Linux computers with a folder shared over SSHFS. Tests: `pip install pytest`, then `pytest`.

Idea and testing: Bence Gregus. The code was written with Claude Code. MIT licence.
