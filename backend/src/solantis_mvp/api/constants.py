# define allowed file extentions for file to impute with Horizon
TARGET_EXTENSIONS = {'.csv', '.parquet'}

# define max size for target file in bytes
MAX_TARGET_SIZE_BYTES = 200 * 1024 * 1024  # 200 MB

# define max size for source files in bytes
MAX_SOURCE_SIZE_BYTES = 200 * 1024 * 1024  # 200 MB

# define allowed file extentions for source files to use for imputation
SOURCE_EXTENSIONS = {
    '.csv',
    '.parquet',
    '.xlsx',
    '.xls',
    '.json',
    '.txt',
}

# mock the bucket name - this later needs to be dynamically set
# based on the environment, for now always use the dev bucket
S3_DEV_BUCKET = 'horizonapp-dev-data-us-east-1'

###
