"""Split the project's plain SQL migrations without splitting quoted comments."""


def statements(text):
    result, current = [], []
    quote = None
    index = 0
    while index < len(text):
        char = text[index]
        if quote:
            current.append(char)
            if char == '\\' and index + 1 < len(text):
                index += 1
                current.append(text[index])
            elif char == quote:
                if index + 1 < len(text) and text[index + 1] == quote:
                    index += 1
                    current.append(text[index])
                else:
                    quote = None
        elif char in "'\"`":
            quote = char
            current.append(char)
        elif char == '#' or (text[index:index + 2] == '--' and (index + 2 == len(text) or text[index + 2].isspace())):
            newline = text.find('\n', index)
            index = len(text) if newline < 0 else newline
            current.append('\n')
        elif text[index:index + 2] == '/*':
            end = text.find('*/', index + 2)
            if end < 0:
                raise ValueError('Unclosed SQL block comment')
            index = end + 1
            current.append(' ')
        elif char == ';':
            statement = ''.join(current).strip()
            if statement:
                result.append(statement)
            current = []
        else:
            current.append(char)
        index += 1
    if quote:
        raise ValueError('Unclosed SQL quote')
    statement = ''.join(current).strip()
    if statement:
        result.append(statement)
    return result
