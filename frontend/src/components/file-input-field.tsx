'use client';

import { Input } from '@/components/ui/input';
import {
  Field,
  FieldLabel,
  FieldDescription,
  FieldError,
} from '@/components/ui/field';

type FileInputFieldProps = {
  // eslint-disable-next-line @typescript-eslint/no-explicit-any
  field: any; // TanStack Form field object
  label: string;
  accept: string;
  description?: string;
};

const FileInputField = ({
  field,
  label,
  accept,
  description,
}: FileInputFieldProps) => {
  const isInvalid =
    field.state.meta.isTouched && field.state.meta.errors.length > 0;

  return (
    <Field data-invalid={isInvalid}>
      <FieldLabel htmlFor={field.name}>{label}</FieldLabel>
      <Input
        id={field.name}
        name={field.name}
        type='file'
        multiple // HTML5 multiple file support (extensible)
        accept={accept}
        onChange={(e) => field.handleChange(e.target.files)}
        onBlur={field.handleBlur}
        aria-invalid={isInvalid}
      />
      {description && <FieldDescription>{description}</FieldDescription>}
      {isInvalid && <FieldError errors={field.state.meta.errors} />}
    </Field>
  );
};

export default FileInputField;
