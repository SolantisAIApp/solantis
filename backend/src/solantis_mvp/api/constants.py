# define allowed file extentions for file to impute with Horizon
TARGET_EXTENSIONS = {'.csv', '.parquet'}

# define max size for target file in bytes
MAX_TARGET_SIZE_BYTES = 200 * 1024 * 1024  # 200 MB

# define max size for source files in bytes
MAX_SOURCE_SIZE_BYTES = 200 * 1024 * 1024  # 200 MB

# define max number of source files accepted per run; the UI sends one,
# so this only bounds callers that post to the API directly
MAX_SOURCE_FILES = 3

# define allowed file extentions for source files to use for imputation
SOURCE_EXTENSIONS = {
    '.csv',
    '.parquet',
    '.xlsx',
    '.xls',
    '.json',
    '.txt',
}
