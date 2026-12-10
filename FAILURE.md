# Documented Bug

During the development and testing phase—back when the program was just a CLI tool without a user interface, I would set it to process one of the test papers. After a while, it would suddenly throw an error. Since I lacked a debugging system, I couldn't determine the cause; all I could see was that the resulting Markdown file was empty or incomplete.

## Why did this happen?

After implementing a debugging system to monitor the model’s "reasoning" and actions, I discovered that the model lacked sufficient intelligence; it would get confused during the process, leading to errors. Consequently, I had to improve the program's robustness and switch to a more capable model to prevent these issues, a necessary step, given that AI is not always deterministic.
