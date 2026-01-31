interface CodeBlockProps {
  children: string;
  language?: 'json' | 'javascript' | 'typescript' | 'python' | 'text';
  className?: string;
}

const CodeBlock = ({
  children,
  language = 'json',
  className = '',
}: CodeBlockProps) => {
  return (
    <pre
      className={`overflow-auto rounded bg-gray-50 p-4 text-xs font-mono ${className}`}
      data-language={language}
    >
      {children}
    </pre>
  );
};

export default CodeBlock;
