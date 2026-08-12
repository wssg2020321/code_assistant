import shlex
import subprocess


def run_shell_command(command: str) -> str:
    arsgs = shlex.split(command)
    if "rm" in arsgs:
        raise ValueError("You are not allowed to use the 'rm' command")
    try:
        result = subprocess.run(
            command, shell=True, capture_output=True, check=True, text=True
        )
        return result.stdout
    except Exception as e:
        return e.stderr


def run_shell_command_by_popen(command: str):
    arsgs = shlex.split(command)
    if "rm" in arsgs:
        raise ValueError("You are not allowed to use the 'rm' command")
    try:
        process = subprocess.Popen(
            args=command,
            shell=True,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
        )
        stdout, stderr = process.communicate(input=command.encode())
        if process.returncode != 0:
            return stderr.decode()
        else:
            return stdout.decode()
    except Exception as e:
        return str(e)


if __name__ == "__main__":
    # print(run_shell_command("dir"))
    print(run_shell_command_by_popen("pwd"))
