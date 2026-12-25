import { TrackedLink } from '@/components/analytics/tracked-link';
import { Fold } from '@/components/landing/fold';
import { Section } from '@/components/landing/section';
import { QUESTIONS, type Question } from '@/lib/site/content';

// the answer's text, with its linked part as a link
function Answer({ answer, link }: Question) {
  if (!link) return <p>{answer}</p>;
  const [before, after] = answer.split(link.text);
  return (
    <p>
      {before}
      <TrackedLink
        href={link.href}
        target='_blank'
        rel='noopener noreferrer'
        event='GitHub Clicked'
        eventProps={{ placement: 'answer' }}
        className='text-brand-accent underline underline-offset-4'
      >
        {link.text}
      </TrackedLink>
      {after}
    </p>
  );
}

export function Questions() {
  return (
    <Section id='faq' title='Questions and answers'>
      <div className='mt-6'>
        {QUESTIONS.map((question) => (
          <Fold key={question.question} title={question.question} isQuestion>
            <Answer {...question} />
          </Fold>
        ))}
      </div>
    </Section>
  );
}
