import matplotlib.pyplot as plt

cum = [
        0.8174025253217649,
        0.9383940262244053,
        0.9683097680270646,
        0.9886192445359734,
        0.9967076689408465,
        0.9985009082717695,
        0.9994518538718712,
        0.9998513100283699,
        1.0,
        1.0,
        1.0,
        1.0,
        1.0,
        1.0,
        1.0,
        1.0,
        1.0,
        1.0,
        1.0,
        1.0,
        1.0,
        1.0,
        1.0,
        1.0,
        1.0,
        1.0,
        1.0,
        1.0,
        1.0
      ]

dim = range(1, len(cum) + 1)

plt.plot(dim, cum)
plt.xlabel('Dimension')
plt.ylabel('Cumulative Explained Variance')
plt.title('Cumulative Explained Variance Curve')
plt.savefig('cum_curve.png', dpi=300)