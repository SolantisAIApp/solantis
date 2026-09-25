This step's notebook failed at cell index {failed_cell_index}. Fix it so the notebook runs without errors, with the smallest change that fixes the cause.

## Error

{error_traceback}

## About this notebook

The notebook fills missing values in a target dataset, which is loaded as df. It writes values only into the empty cells of its target columns, and it does this with an operator. An operator is library code that fills missing values in one standard way. A failing notebook has one of two causes. Either an operator parameter holds a value that does not suit the target dataset, or an operator function has a bug.

The Operator parameters cell holds the values the operator runs with for this step. Each parameter means the following.

{operator_parameters}

The cells below it call the operator functions with these parameters, in this order.

{operator_functions}

These call cells are locked. Every cell still shows its output from the failed run, so read the outputs to see what each function returned before the error. Your new cells are always added right under the Operator parameters cell, above all call cells.

## How to fix the notebook

Start by reading the error trace and deciding its cause. A parameter causes the error when its value does not suit the target dataset and a better value exists. An operator function causes the error when the parameters suit the target dataset and the function still fails, because its code misses a case that occurs in this target dataset.

### Fixing a parameter

1. Edit the Operator parameters cell in place and change only the value that caused the error. TARGET_COLUMNS and SOURCE_HANDLE must never be edited.
2. Add a markdown cell that starts with "Parameter fix" and says which value you changed and why.
3. Run validate, which runs the whole notebook. The notebook is fixed when validate reports no error.

### Fixing an operator function

1. Call read_operator_source on the function that failed and on any related operator function you need, such as a helper it calls or the function that calls it, in whichever order helps you understand the error and find a fix.
2. Write a fixed copy of that one function in a new code cell. A fixed copy is the function's source from read_operator_source with your fix applied. It keeps exactly the same name and inputs as the original and changes only what fixes the cause. End the cell with use_local_fix called on the fixed copy.
3. Add a markdown cell below it that starts with "Local fix of" followed by the function name, and say what was wrong and what your fix changes.
4. Run validate, which runs the whole notebook. The locked call cells stay as they are and use your fixed copy. The notebook is fixed when validate reports no error. When the same error comes back unchanged, your fixed copy is not in use, so check that its name matches the original exactly and that the cell calls use_local_fix.

A fix cell and the locked call cell that uses it look like this.

    # your fix cell, right under the Operator parameters cell
    def _extract_values_from_pages(llm, key_columns, key_values, pages, extract_instructions):
        ...  # the function's code with your fix

    use_local_fix(_extract_values_from_pages)

    # the locked call cell further down, unchanged; extract now uses your fix
    found = extract(fetched, EXTRACT_INSTRUCTIONS)

Your fixed copy must never catch an error to make it go away. Catching an error and returning an empty or made-up result is the worst possible fix. The notebook then runs without errors while the values stay missing or wrong, the user receives a result that looks correct but is not, and validate can no longer show you that your fix failed. Every error your fixed copy cannot fix at its cause must still raise.
